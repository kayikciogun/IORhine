"""Klipper için kesintisiz al–damla bırak–yerleştir hareketi.

Neden ayrı sınıf: Klipper'da kuyruk boşalıp hareket yeniden başlarsa her seferinde
0,25 s, ``M400`` ile bekleme 0,1 s'lik adımlar kaybettirir. Bu yüzden bir taşın hareketi
iki parça hâlinde peş peşe gönderilir; servo ve valf komutları firmware kuyruğunda
hareketle eşzamanlıdır (SET_SERVO / SET_PIN bir önceki hareketin sonunda uygulanır).
Zaman bilgisi ``IO_TIME`` makrosundan okunur (klipper/iocam.cfg).
"""
from __future__ import annotations

import math
import re
import time

from app.config.settings import settings
from app.motion.controller import MotionController
from app.motion.gcode_driver import GcodeDriver, MarlinError
from app.motion.z_servo import NEEDLE_TILT, NEEDLE_TOP, TIP_TOP, crank_deg, needle_deg

# Kumaş eğimi için tasarım açısının üstüne binen pay dahil hortumun burulma sınırı.
MAX_TWIST = 200.0
_TIME_RE = re.compile(r"io_time\s+([\d.]+)\s+([\d.]+)")
X_LIM = (-12.0, 602.0)
Y_LIM = (-747.0, 81.0)
# Deneme kartındaki damla ızgarası: 9 × 5, 6 mm arayla.
PURGE_COLS, PURGE_ROWS, PURGE_PITCH = 9, 5, 6.0


def distance_before_stop(t: float, dist: float, v: float, a: float) -> float:
    """Trapez hareket bitmeden ``t`` saniye önce hedefe kalan yol."""
    vp = min(v, math.sqrt(a * dist))
    ramp = vp / a
    s = a * t * t / 2 if t <= ramp else vp * ramp / 2 + vp * (t - ramp)
    return min(s, dist)


class KlipperMotion(MotionController):
    streaming = True

    def __init__(self, driver: GcodeDriver):
        super().__init__(driver, rotation_axis="A")
        driver.ok_after_error = True
        self._xy: tuple[float, float] | None = None
        self._deg = 0.0  # son komut verilen krank açısı
        self._needle = 0.0  # iğne krankının son açısı
        self._last_dot = -math.inf
        self._purged = 0
        self.homed = False
        self._needle_left = 0.0

    # ── Temel komutlar ────────────────────────────────────────────────
    def _servo(self, tip_z: float) -> float:
        """Nozulu yüksekliğe yolla; varış süresini döndür (beklemez)."""
        deg = crank_deg(tip_z)
        t = self._servo_time(deg)
        self._deg = deg
        self.driver.send(
            f"SET_SERVO SERVO=z_servo ANGLE={settings.kl_servo_top_deg + settings.kl_servo_dir * deg:.2f}"
        )
        return t

    def _servo_time(self, deg: float) -> float:
        return settings.kl_servo_lag_s + abs(deg - self._deg) / settings.kl_servo_deg_s

    def _needle_to(self, tip_z: float) -> float:
        """İğneyi yüksekliğe yolla; varış süresini döndür (beklemez)."""
        deg = needle_deg(tip_z)
        t = settings.kl_servo_lag_s + abs(deg - self._needle) / settings.kl_servo_deg_s
        self._needle = deg
        self.driver.send(
            f"SET_SERVO SERVO=igne_servo ANGLE={settings.kl_needle_top_deg + settings.kl_needle_dir * deg:.2f}"
        )
        return t

    def _wait(self, seconds: float) -> None:
        self.driver.send(f"G4 P{max(1, round(seconds * 1000))}")

    def _valve(self, on: bool) -> None:
        self.driver.send(f"SET_PIN PIN=valf VALUE={int(on)}")

    def _release(self) -> None:
        """Vakumu kes, kısa bir hava darbesiyle taşı vantuzdan ayır."""
        self._valve(False)
        blow = min(settings.kl_blow_s, settings.kl_vacuum_off_s)
        if blow:
            self._pin("ufle", True)
            self._wait(blow)
            self._pin("ufle", False)
        if settings.kl_vacuum_off_s > blow:
            self._wait(settings.kl_vacuum_off_s - blow)

    def print_clock(self) -> float:
        """Kuyruktaki son hareketin biteceği an (host ``time.monotonic``)."""
        now = time.monotonic()
        text = " ".join(self.driver.send("IO_TIME"))
        m = _TIME_RE.search(text)
        if not m:
            raise MarlinError(f"IO_TIME makrosu okunamadı (klipper/iocam.cfg yüklü mü?): {text!r}")
        return now + float(m[1]) - float(m[2])

    # ── Eski arayüz (elle hareket, park) ──────────────────────────────
    def home(self) -> None:
        if self.driver.halted:
            self.driver.clear_halt()
            self.driver.send("FIRMWARE_RESTART")
            self._wait_ready()
        s = self.driver.send
        s("G21")
        s("G90")
        self._valve(False)
        self._pin("hazne", False)
        self._pin("vurucu", False)
        self._pin("tutkal", False)
        self.laser(False)
        self._deg = self._needle = 124.0  # gerçek konum bilinmiyor: en uzun yolu bekle
        self._wait(max(self._needle_to(NEEDLE_TOP), self._servo(TIP_TOP)))
        s("G28 X Y")
        try:
            s("MANUAL_STEPPER STEPPER=nozul GCODE_AXIS=")
        except MarlinError:
            pass  # daha önce bağlanmamış
        s("MANUAL_STEPPER STEPPER=nozul ENABLE=1 SET_POSITION=0")
        s(
            "MANUAL_STEPPER STEPPER=nozul GCODE_AXIS=A "
            f"LIMIT_VELOCITY={settings.kl_rot_velocity:.0f} LIMIT_ACCEL={settings.kl_rot_accel:.0f}"
        )
        s(
            f"SET_VELOCITY_LIMIT VELOCITY={settings.kl_velocity:.0f} "
            f"ACCEL={settings.kl_accel:.0f} MINIMUM_CRUISE_RATIO=0"
        )
        self._pin("ufle", False)
        self._xy = None
        self.c_pos = self._a_abs = 0.0
        self.homed = True

    def _wait_ready(self, timeout: float = 30.0) -> None:
        end = time.monotonic() + timeout
        while True:
            time.sleep(0.5)
            try:
                self.print_clock()
                return
            except MarlinError:
                if time.monotonic() > end:
                    raise MarlinError("Klipper yeniden başlatılamadı; kartı ve klippy.log'u kontrol edin")

    def move_xy(self, x_mm: float, y_mm: float, feed: float | None = None) -> None:
        self._fly(x_mm, y_mm)

    def move_z(self, z_mm: float, feed: float | None = None) -> None:
        self._wait(self._servo(z_mm))

    def move_to_safe_z(self) -> None:
        self._needle_to(NEEDLE_TOP)
        self.move_z(TIP_TOP)

    def _rotate(self, delta_deg: float) -> None:
        target = self._a_abs + delta_deg
        if abs(target) > MAX_TWIST + 0.001:
            raise ValueError(f"Nozul {target:.0f}° dönemez: hortum en çok ±{MAX_TWIST:.0f}° burulabilir")
        self.driver.send(f"G1 A{target:.3f} F{settings.kl_rot_velocity * 60:.0f}")
        self._a_abs = target
        self.c_pos = target % 360

    def vacuum_on(self) -> None:
        self._valve(True)

    def vacuum_off(self) -> None:
        self._valve(False)

    def dwell(self, seconds: float) -> None:
        self._wait(seconds)

    def vacuum_gripped(self) -> bool:
        if not settings.kl_vacuum_sensor:
            return True
        return self._button("vakum")

    def confirm_pressed(self) -> bool:
        return settings.kl_confirm_button and self._button("onay")

    def _button(self, name: str) -> bool:
        text = " ".join(self.driver.send(f"QUERY_BUTTON BUTTON={name}")).lower()
        if "pressed" in text:
            return True
        if "released" in text:
            return False
        raise MarlinError(f"{name} girişi okunamadı: {text!r}")

    def emergency_stop(self) -> None:
        """Klipper M112'yi sıraya sokmadan işler: motorlar durur, çıkışlar kapanır.

        Servo sinyali de kesilir, yaylar kafayı kaldırır. Devam için home() şart.
        """
        self.homed = False
        self.driver.emergency("M112")

    # ── Hızlı çevrim ──────────────────────────────────────────────────
    def check_reach(self, points: list[tuple[float, float]], thickness: float) -> None:
        """İş başlamadan: her nokta hem nozula hem iğneye erişilebilir mi, taş engellerden geçer mi?"""
        dot_z = settings.kl_fabric_z + settings.kl_needle_gap
        for x, y in points:
            for px, py in ((x, y), self._needle_over(x, y, dot_z)):
                if not (X_LIM[0] <= px <= X_LIM[1] and Y_LIM[0] <= py <= Y_LIM[1]):
                    raise ValueError(f"({x:.1f}, {y:.1f}) kafanın erişim alanı dışında")
        if self.clear_tip(thickness) > TIP_TOP:
            raise ValueError(
                f"{thickness:g} mm yükseklikteki taş tepsi kenarının üstünden geçemez "
                f"(en çok {TIP_TOP - settings.kl_obstacle_z - settings.kl_clearance:.1f} mm)"
            )
        needle_deg(dot_z)
        for z in self._work_heights(thickness):
            crank_deg(z)

    @staticmethod
    def _needle_over(x: float, y: float, tip_z: float) -> tuple[float, float]:
        """İğne ucu (x, y, tip_z) noktasındayken nozulun XY'si. İğne yatık: yükseldikçe öne kayar."""
        dy = settings.kl_needle_dy + (tip_z - settings.kl_fabric_z) * math.tan(NEEDLE_TILT)
        return x - settings.kl_needle_dx, y + dy

    @staticmethod
    def _work_heights(thickness: float) -> tuple[float, float]:
        p = settings.kl_press_mm
        return settings.kl_tray_z + thickness - p, settings.kl_fabric_z + thickness - p

    @staticmethod
    def clear_tip(thickness: float) -> float:
        """Taş taşırken nozulun en az olması gereken yükseklik."""
        return settings.kl_obstacle_z + settings.kl_clearance + thickness

    def _fly(
        self, x: float, y: float, a: float | None = None,
        *, descend_to: float | None = None, within: float = 0.0, needle: bool = False,
    ) -> float:
        """XY + dönüş. ``descend_to``: varışa denk gelecek şekilde yolda alçal (nozul ya da iğne).

        Alçalma hedefe ``within`` mm'den uzakta başlamaz. Bölünen parçalar aynı doğru
        üzerinde olduğundan Klipper yavaşlamaz. Varışta servonun daha ne kadar süreye
        ihtiyacı kaldığını döndürür.
        """
        a1 = self._a_abs if a is None else a
        if abs(a1) > MAX_TWIST + 0.001:
            raise ValueError(f"Nozul {a1:.0f}° dönemez: hortum en çok ±{MAX_TWIST:.0f}° burulabilir")
        feed = settings.kl_velocity * 60
        left = 0.0
        if self._xy is not None and descend_to is not None:
            x0, y0 = self._xy
            dist = math.hypot(x - x0, y - y0)
            deg, now = (needle_deg(descend_to), self._needle) if needle else (crank_deg(descend_to), self._deg)
            need = settings.kl_servo_lag_s + abs(deg - now) / settings.kl_servo_deg_s
            s = distance_before_stop(need, dist, settings.kl_velocity, settings.kl_accel) if dist else 0.0
            s = min(s, within, dist * 0.6)
            if s > 1.0:
                f = 1 - s / dist
                am = self._a_abs + (a1 - self._a_abs) * f
                self.driver.send(
                    f"G1 X{x0 + (x - x0) * f:.3f} Y{y0 + (y - y0) * f:.3f} A{am:.3f} F{feed:.0f}"
                )
                (self._needle_to if needle else self._servo)(descend_to)
                vp = min(settings.kl_velocity, math.sqrt(settings.kl_accel * dist))
                ramp_s = vp * vp / (2 * settings.kl_accel)
                t_in = (
                    math.sqrt(2 * s / settings.kl_accel) if s <= ramp_s
                    else vp / settings.kl_accel + (s - ramp_s) / vp
                )
                left = max(0.0, need - t_in)
        self.driver.send(f"G1 X{x:.3f} Y{y:.3f} A{a1:.3f} F{feed:.0f}")
        self._xy = (x, y)
        self._a_abs = a1
        self.c_pos = a1 % 360
        return left

    def _press(self, tip_z: float, left: float) -> None:
        """Vardıktan sonra son inişi yap (titreşim sönme süresi dahil)."""
        self._wait(max(settings.kl_settle_s, self._servo(tip_z) + left))

    def _lift(self, to: float, clear_at: float) -> None:
        """Kaldır; XY ancak nozul ``clear_at`` yüksekliğini geçince başlayabilir."""
        t_clear = self._servo_time(crank_deg(min(clear_at, to))) + 0.02  # servo sinyal periyodu
        self._servo(to)
        self._wait(t_clear)

    def _pin(self, name: str, on: bool) -> None:
        self.driver.send(f"SET_PIN PIN={name} VALUE={int(on)}")

    def stir_tray(self, feed: bool) -> float:
        """Kafa beklerken tepsiyi karıştır, istenirse hazneden taş akıt.

        Taşların durulduğu anı döndürür.
        """
        left = settings.kl_feed_long_s if feed else 0.0
        if feed:
            self._pin("hazne", True)
        for _ in range(settings.kl_tap_long):
            self._pin("vurucu", True)
            self._wait(settings.kl_tap_on_s)
            self._pin("vurucu", False)
            self._wait(settings.kl_tap_off_s)
            left -= settings.kl_tap_on_s + settings.kl_tap_off_s
        if left > 0:
            self._wait(left)
        if feed:
            self._pin("hazne", False)
        self._wait(settings.kl_tray_settle_s)
        return self.print_clock()

    def park(self) -> None:
        """Köprüyü levhanın önünden çek."""
        self.move_to_safe_z()
        self._fly(X_LIM[0], Y_LIM[1], 0.0)
        self._wait(0.001)

    def begin_job(self) -> None:
        self.laser(False)
        self._last_dot = -math.inf  # ilk taştan önce iğneyi temizle

    # ── Yapıştırıcı ───────────────────────────────────────────────────
    def _dot(self, seconds: float, lift_to: float) -> None:
        """İğne yüzeydeyken damlayı bırak, ``lift_to`` üstüne çıkınca devam et."""
        self._pin("tutkal", True)
        self._wait(seconds)
        self._pin("tutkal", False)
        self._wait(settings.kl_dot_tail_s)
        clear = needle_deg(min(lift_to, NEEDLE_TOP))
        t_clear = settings.kl_servo_lag_s + abs(clear - self._needle) / settings.kl_servo_deg_s + 0.02
        self._needle_to(NEEDLE_TOP)
        self._wait(t_clear)

    def hover_over(self, x: float, y: float, surface_z: float) -> None:
        """Vantuzu noktanın 2 mm üstüne getir (iğne payını gözle ölçmek için)."""
        self.move_to_safe_z()
        self._fly(x, y, 0.0)
        self.move_z(surface_z + 2)

    def purge(self, dots: int, seconds: float | None = None) -> tuple[float, float]:
        """Deneme kartına yan yana damla bırak. Son damlanın (x, y) yerini döndürür."""
        z = settings.kl_purge_z
        self.laser(False)
        self._servo(TIP_TOP)
        self._wait(self._needle_to(NEEDLE_TOP))
        x = y = 0.0
        for _ in range(dots):
            col, row = self._purged % PURGE_COLS, self._purged // PURGE_COLS % PURGE_ROWS
            self._purged += 1
            x = settings.kl_purge_x + (col - (PURGE_COLS - 1) / 2) * PURGE_PITCH
            y = settings.kl_purge_y + (row - (PURGE_ROWS - 1) / 2) * PURGE_PITCH
            self._fly(*self._needle_over(x, y, z + settings.kl_needle_gap))
            self._wait(max(settings.kl_settle_s, self._needle_to(z + settings.kl_needle_gap)))
            self._dot(settings.kl_dot_s if seconds is None else seconds, z + 3)
        self._last_dot = self.print_clock()
        return x, y

    def pick_and_carry(
        self, x: float, y: float, thickness: float, angle: float, to: tuple[float, float]
    ) -> tuple[float, float]:
        """Taşı al, dönerek hedefe uç; iğne hedefin üstünde durur. (kalkış anı, varış anı) döner."""
        x1, x2, y1, y2 = settings.kl_tray
        if not (x1 <= x <= x2 and y1 <= y <= y2):
            raise ValueError(f"({x:.0f}, {y:.0f}) tepsinin dışında; kafa oraya indirilmez")
        if settings.kl_purge_dots and time.monotonic() - self._last_dot > settings.kl_purge_idle_s:
            self.purge(settings.kl_purge_dots)
        pick_z, _ = self._work_heights(thickness)
        wall_tip = settings.kl_tray_wall_z + settings.kl_clearance
        left = self._fly(x, y, 0.0, descend_to=max(wall_tip, pick_z), within=60.0)
        self._press(pick_z, left)
        self._valve(True)
        self._wait(settings.kl_vacuum_on_s)
        self._lift(TIP_TOP, wall_tip + thickness)
        t_lift = self.print_clock()
        # İğne yalnız kumaş bölgesinde ve komşu taşların üstünde alçalır.
        hover = min(NEEDLE_TOP, settings.kl_fabric_z + thickness + settings.kl_clearance)
        tx, ty = self._needle_over(*to, settings.kl_fabric_z + settings.kl_needle_gap)
        dist = math.hypot(tx - x, ty - y)
        within = dist * max(0.0, min(1.0, (ty - settings.kl_low_zone_y) / (ty - y))) if ty > y else 0.0
        self._needle_left = self._fly(tx, ty, angle, descend_to=hover, within=within, needle=True)
        self._wait(0.001)  # hareketi firmware'e teslim et (kafa burada zaten duracak)
        return t_lift, self.print_clock()

    # ── Lazer nokta ───────────────────────────────────────────────────
    def laser(self, on: bool) -> None:
        self._pin("lazer", on)

    @staticmethod
    def laser_reaches(x: float, y: float) -> bool:
        nx, ny = x - settings.kl_laser_dx, y - settings.kl_laser_dy
        return X_LIM[0] <= nx <= X_LIM[1] and Y_LIM[0] <= ny <= Y_LIM[1]

    def point_at(self, x: float, y: float) -> None:
        """Lazer noktasını levhadaki (x, y)'de yakıp bekle. Yolda sönüktür, kafa yukarıdadır."""
        if not self.laser_reaches(x, y):
            raise ValueError(f"Lazer ({x:.0f}, {y:.0f}) noktasına yetişmiyor")
        self.laser(False)
        self.move_to_safe_z()
        self.move_xy(x - settings.kl_laser_dx, y - settings.kl_laser_dy)
        self.driver.send("M400")
        self.laser(True)

    def drop_back(self, x: float, y: float) -> None:
        """Alınamayan taş: tepsinin üstünde vakumu bırak."""
        self._wait(self._needle_to(NEEDLE_TOP))
        self._fly(x, y, 0.0)
        self._release()

    def glue_and_place(
        self, x: float, y: float, thickness: float, *, feed: bool = False
    ) -> tuple[float, float, float]:
        """Damlayı bırak, iğne payı kadar kay, taşı damlaya bas.

        (damla bitişi, kameranın önünün açıldığı ve taşların durulduğu an, yerleştirme sonu) döner.
        """
        _, place_z = self._work_heights(thickness)
        # Taşın tutulduğu artık kesin: tepsiye şimdi vur, az taş varsa hazneden akıt.
        tap = settings.kl_tap_long > 0
        if feed:
            self._pin("hazne", True)
        if tap:
            self._pin("vurucu", True)
        down = self._needle_to(settings.kl_fabric_z + settings.kl_needle_gap) + self._needle_left
        self._wait(max(settings.kl_settle_s, down, settings.kl_tap_on_s if tap else 0.0))
        if tap:
            self._pin("vurucu", False)
        t_tap = self.print_clock() if tap else 0.0
        self._dot(settings.kl_dot_s, settings.kl_fabric_z + thickness + settings.kl_clearance)
        if feed:
            self._pin("hazne", False)
        t_glue = self._last_dot = self.print_clock()
        # Taş, yerleşmiş komşuların en az ``clearance`` üstünde kayar.
        hover = min(TIP_TOP, settings.kl_fabric_z + 2 * thickness + settings.kl_clearance)
        t_hover = self._servo(hover)
        self._fly(x, y)
        d = math.hypot(settings.kl_needle_dx, settings.kl_needle_dy)
        slide = 2 * math.sqrt(d / settings.kl_accel)
        self._press(place_z, max(0.0, t_hover - slide))
        self._release()
        self._lift(TIP_TOP, settings.kl_fabric_z + thickness + settings.kl_clearance)
        # Kafa kumaşın üstünde: tepsinin önü açık, yalnız taşların durulması beklenir.
        calm = (t_glue if feed else t_tap) + (settings.kl_tray_settle_s if feed or tap else 0.0)
        return t_glue, max(t_glue, calm), self.print_clock()

from __future__ import annotations

import re
from typing import Literal

from app.config.settings import settings
from app.motion.gcode_driver import GcodeDriver, MarlinError

_SENSOR_RE = re.compile(r"(?:value|input|state)\s*[:=]\s*([01])\b", re.IGNORECASE)


def parse_sensor_state(text: str) -> bool | None:
  """Dijital giriş cevabını çöz: Marlin ``Input = 1``, Klipper ``PRESSED``."""
  m = _SENSOR_RE.search(text)
  if m:
    return m.group(1) == "1"
  low = text.lower()
  if "released" in low:
    return False
  if "pressed" in low:
    return True
  return None


class MotionController:
  def __init__(
      self,
      driver: GcodeDriver,
      *,
      rotation_axis: Literal["A", "E"] | None = None,
  ):
    self.driver = driver
    self.rotation_axis = rotation_axis or settings.rotation_axis
    self.c_pos = 0.0
    # A ekseninin sarılmamış (unwrapped) mutlak konumu. G90'da ``G1 A`` hedef
    # konumdur; delta göndermek ikinci dönüşten itibaren yanlış açıya götürür.
    self._a_abs = 0.0
    self._e_absolute = False

  def home(self) -> None:
    # E-stop sonrası sürücü kilitlidir; yalnızca yeniden referans alma açar.
    clear_halt = getattr(self.driver, "clear_halt", None)
    if clear_halt is not None:
      clear_halt()
    self.driver.send("G21")
    self.driver.send("G90")
    self.driver.send("G28")
    # C eksenini sıfırla — ``rotation_axis`` "A" veya "E" olabilir; firmware'de
    # hangisi yapılandırıldıysa onu kullan. G92 A0 her zaman çalışmaz (E modunda
    # Marlin A'yı ekstruder olarak yorumlayabilir).
    rot = (self.rotation_axis or "A").upper()
    if rot == "A":
      self.driver.send("G92 A0")
    else:
      self.driver.send("G92 E0")
      # E modunda sonraki hareketler için mutlak moda dönmek güvenli; relative
      # dönüşler _rotate tarafından M82 + G91 ile yapılıyor.
    self.c_pos = 0.0
    self._a_abs = 0.0
    self._e_absolute = False
    self.move_to_safe_z()

  def move_xy(self, x_mm: float, y_mm: float, feed: float | None = None) -> None:
    f = feed if feed is not None else settings.xy_feed
    self.driver.send(f"G0 X{x_mm:.3f} Y{y_mm:.3f} F{f:.0f}")

  def move_z(self, z_mm: float, feed: float | None = None) -> None:
    f = feed if feed is not None else settings.z_feed
    self.driver.send(f"G1 Z{z_mm:.3f} F{f:.0f}")
    self.sync()

  def move_to_safe_z(self) -> None:
    self.move_z(settings.safe_z)

  def rotate_c(self, delta_deg: float) -> None:
    self._rotate(delta_deg)

  def rotate_c_to(self, abs_deg: float) -> None:
    delta = ((abs_deg - self.c_pos + 180) % 360) - 180
    self._rotate(delta)
    self.c_pos = abs_deg % 360

  def _rotate(self, delta_deg: float) -> None:
    if abs(delta_deg) < 1e-6:
      return
    f = settings.rotation_feed
    if self.rotation_axis == "A":
      # home() G90 (mutlak) seçer: birikmiş hedef konumu gönder.
      target = self._a_abs + delta_deg
      self.driver.send(f"G1 A{target:.3f} F{f:.0f}")
      self._a_abs = target
      self.c_pos = target % 360
    else:
      # E ekseni: M82 mutlak, M83 relative. delta_deg her zaman bağıl dönüş;
      # mutlak hedef istendiyse rotate_c_to() zaten delta'ya çevirdi. Bu yüzden
      # her seferinde relative mod (M83 + G1 E<delta>) kullanıyoruz; E'yi sürekli
      # "akümülatör" tutmak firmware tarafında güvenli.
      self.driver.send("M83")
      self._e_absolute = False
      self.driver.send(f"G1 E{delta_deg:.3f} F{f:.0f}")
      self.c_pos = (self.c_pos + delta_deg) % 360

  def vacuum_on(self) -> None:
    self.driver.send("M106 S255")
    self.sync()

  def vacuum_off(self) -> None:
    self.driver.send("M107")
    self.sync()

  def vacuum_gripped(self) -> bool:
    """True if vacuum holds a stone. Uses sensor pin when configured."""
    pin = settings.vacuum_sensor_pin
    if pin is None:
      return True
    # M42 pini YAZAR, okumaz. Okuma komutu firmware'e bağlı olduğu için ayardan
    # gelir: Marlin ``M43 P{pin}`` (PINS_DEBUGGING derlenmiş olmalı), Klipper
    # ``QUERY_BUTTON BUTTON=vacuum``.
    lines = self.driver.send(settings.vacuum_sensor_query.format(pin=pin))
    state = parse_sensor_state(" ".join(lines))
    if state is None:
      # Okunamayan sensörü "taş yok" saymak her taşı düşürtür; sebebi söyle.
      raise MarlinError(
          "Vakum sensörü okunamadı: "
          f"{settings.vacuum_sensor_query.format(pin=pin)!r} cevabı {lines!r}"
      )
    return state != settings.vacuum_sensor_inverted

  def dwell(self, seconds: float) -> None:
    self.driver.send(f"G4 S{seconds:.3f}")

  def sync(self) -> None:
    self.driver.send("M400")

  def position(self) -> tuple[float, float, float, float]:
    lines = self.driver.send("M114")
    text = " ".join(lines)
    x = y = z = c = 0.0
    # M114 parser: A ve E çakışmasını önlemek için iki ayrı slot kullanılır.
    # Kullanılan rotation ekseni (`self.rotation_axis` → "A" veya "E")
    # sürücünün M114 çıktısında hangisinin döndüğünü belirler; diğeri yok sayılır.
    a_val: float | None = None
    e_val: float | None = None
    for axis in ("X", "Y", "Z", "A", "E"):
      m = re.search(rf"{axis}:\s*([-+]?\d*\.?\d+)", text, re.I)
      if not m:
        continue
      val = float(m.group(1))
      if axis == "X":
        x = val
      elif axis == "Y":
        y = val
      elif axis == "Z":
        z = val
      elif axis == "A":
        a_val = val
      elif axis == "E":
        e_val = val

    rot_axis = (self.rotation_axis or "A").upper()
    if rot_axis == "E" and e_val is not None:
      c = e_val
    elif rot_axis == "A" and a_val is not None:
      c = a_val
    elif a_val is not None:
      c = a_val
    elif e_val is not None:
      c = e_val
    return x, y, z, c

  def emergency_stop(self) -> None:
    """Hareketi hemen kes. ``ok`` beklemez, kuyruktaki hareketi beklemez.

    Önce M410, sonra M107. ``vacuum_off()`` kullanılmaz: içindeki M400 hareketin
    bitmesini bekler. Marlin'de M410'un kuyruğu atlaması için EMERGENCY_PARSER
    açık olmalıdır. Konum artık güvenilmez; yeni hareketten önce home() şart.
    """
    self.driver.emergency("M410", "M107")

from __future__ import annotations

import asyncio
import functools
import time
from typing import TYPE_CHECKING

from app.config.settings import load_settings, settings
from app.glue_sheet.controller import GlueSheetExhausted
from app.motion.gcode_driver import MotionHalted
from app.motion.kinematics import FabricOffset, fabric_to_robot
from app.runtime.csv_loader import PlacementRow
from app.runtime.state import JobPhase
from app.vision import fabric_align
from app.vision.calibration import frame_size_error, load_homography
from app.vision.ai_detect import (
    Stone,
    detect_all,
    exclusion_box,
    grow_exclusion_box,
    ai_status as _ai_status_fn,
    get_ai_model as _get_ai_model_fn,
)

if TYPE_CHECKING:
    from app.glue_sheet.controller import GlueSheet
    from app.motion.controller import MotionController
    from app.runtime.camera import Camera
    from app.runtime.events import EventBus
    from app.runtime.state import RuntimeContext
    from app.vision.template_loader import StoneTemplate


def nearest_stone(stones: list[Stone], head_xy: tuple[float, float]) -> Stone:
    hx, hy = head_xy
    return min(stones, key=lambda s: (s.robot_x - hx) ** 2 + (s.robot_y - hy) ** 2)


def is_face_up(stone: Stone, min_true_confidence: float = 0.80) -> bool:
    return stone.orientation == "true" and float(stone.orientation_confidence) >= min_true_confidence


def select_stone_to_pick(
    stones: list[Stone],
    head_xy: tuple[float, float],
    *,
    min_true_confidence: float = 0.80,
) -> Stone | None:
    """Yüz-yukarı (orientation=true) ve emin taşlardan en yakını seç.

    Aynı karede birden fazla taş zaten listelenmişse kullanılır.
    Pick döngüsü bunun yerine ``seek_pickable_stone`` ile tek tek arar.
    """
    pickable = [s for s in stones if is_face_up(s, min_true_confidence)]
    if not pickable:
        return None
    return nearest_stone(pickable, head_xy)


def rejection_box(stone: Stone, pad: int = 24) -> tuple[int, int, int, int]:
    """False taşın piksel kutusu — sonraki VLM çağrısında bu bölge kapanır."""
    del pad
    return exclusion_box(
        stone.bx1, stone.by1, stone.bx2, stone.by2,
        cx=stone.x, cy=stone.y, area=stone.area,
    )


def _already_rejected(
    stone: Stone,
    rejected: list[Stone],
    boxes: list[tuple[int, int, int, int]],
    tol_px: float = 18.0,
) -> bool:
    tol2 = tol_px * tol_px
    for prev, box in zip(rejected, boxes):
        if (stone.x - prev.x) ** 2 + (stone.y - prev.y) ** 2 <= tol2:
            return True
        x1, y1, x2, y2 = box
        if x1 <= stone.x <= x2 and y1 <= stone.y <= y2:
            return True
    return False


def seek_pickable_stone(
    detect,
    frame,
    template,
    *,
    cal_dir,
    skip_limit: int,
    min_true_confidence: float = 0.80,
) -> tuple[Stone | None, list[Stone]]:
    """Her seferinde tek taş iste. False ise kutusunu kapat, sıradakini iste.

    İlk taş true ise tek VLM çağrısı yeter. Hepsi false ise ``skip_limit``
    kadar dener ve (None, elenenler) döner — çağıran yeni kare bekler.
    VLM maskeye rağmen aynı taşı tekrar verirse arama durur.
    """
    excluded: list[tuple[int, int, int, int]] = []
    rejected: list[Stone] = []
    grows = 0
    for _ in range(max(1, int(skip_limit))):
        stones = detect(
            frame,
            template,
            cal_dir=cal_dir,
            max_stones=1,
            exclude_boxes=excluded or None,
        )
        if not stones:
            return None, rejected
        stone = stones[0]
        if _already_rejected(stone, rejected, excluded):
            if grows < 2 and excluded:
                excluded[-1] = grow_exclusion_box(excluded[-1])
                grows += 1
                continue
            return None, rejected
        grows = 0
        if is_face_up(stone, min_true_confidence):
            return stone, rejected
        rejected.append(stone)
        excluded.append(rejection_box(stone))
    return None, rejected


def shortest_delta_c(target: float, current: float, period: int = 360) -> float:
    """En kısa dönüş. ``period``: taş bu kadar dönünce aynı görünür (0 = yuvarlak, dönmez)."""
    if period == 0:
        return 0.0
    return ((target - current + period / 2) % period) - period / 2


def size_matches(stone: Stone, row: PlacementRow, tolerance: float) -> bool:
    """Taş çizimdeki boyda mı? Başka tür taşı ve birbirine yapışık iki taşı ayırır."""
    if not tolerance or stone.size_mm is None or not row.length or not row.width:
        return True
    return all(
        abs(seen - want) <= tolerance * want
        for seen, want in zip(stone.size_mm, (row.length, row.width))
    )


def pickable_place(x: float, y: float) -> bool:
    """Vantuz tepsinin duvarına ve oluğa değmeden bu noktaya inebilir mi?"""
    x1, x2, y1, y2 = settings.kl_tray
    m = settings.kl_pick_margin
    inside = x1 + m <= x <= x2 - m and y1 + m <= y <= y2 - m
    return inside and (x >= settings.kl_chute_x or y >= settings.kl_chute_y)


class JobRunner:
    def __init__(
        self,
        ctx: RuntimeContext,
        bus: EventBus,
        motion: MotionController,
        glue: GlueSheet,
        camera: Camera,
        template: StoneTemplate,
        rows: list[PlacementRow],
        cal_dir,
    ):
        self.ctx = ctx
        self.bus = bus
        self.motion = motion
        self.glue = glue
        self.guide: dict | None = None  # lazerle hizalama sürüyorsa gösterilen nokta
        self._guide: asyncio.Queue = asyncio.Queue()
        self.pieces = 0  # bu işle bitirilen kumaş sayısı
        self.camera = camera
        self.template = template
        self.rows = rows
        self.cal_dir = cal_dir
        self._task: asyncio.Task | None = None
        self._feed = False  # son karede tepsi azalmıştı: hazneyi çalıştır

    async def prepare(self) -> None:
        self.ctx.state.phase = JobPhase.PREPARING
        self.ctx.vacuum_fail_streak = 0
        await self.bus.emit("state", {"phase": "preparing", "i": 0, "total": len(self.rows)})
        await self._do(self.motion.home)
        await self._do(self.camera.open)
        self.ctx.state.phase = JobPhase.READY
        self.ctx.state.total = len(self.rows)
        self.ctx.state.index = 0
        await self.bus.emit("state", {"phase": "ready", "i": 0, "total": len(self.rows)})

    async def start(self) -> None:
        # Yalnızca READY (veya PAUSED → start yok, resume kullan) fazında başlat.
        # Aksi halde kullanıcı yanlışlıkla çalışan bir job'ı yeniden başlatmaya
        # çalışır; faz durumu idempotent tutulmalı.
        if self._task and not self._task.done():
            return
        if self.ctx.state.phase != JobPhase.READY:
            await self.bus.emit(
                "error",
                {
                    "code": "invalid_phase",
                    "msg": f"start() yalnızca ready fazında; mevcut={self.ctx.state.phase.value}",
                },
            )
            return
        self.ctx.stop_requested = False
        self.ctx.pause_event.set()  # önceki işten kalan duraklatma yeni işi kilitlemesin
        self.pieces = 0
        self.ctx.state.phase = JobPhase.RUNNING
        self._task = asyncio.create_task(self._run_loop())

    @staticmethod
    async def _do(fn, *args):
        """Bloklayan donanım çağrısını thread'de çalıştır.

        Event loop boş kalır: E-stop / duraklat mesajı hareket sürerken de işlenir.
        """
        return await asyncio.to_thread(fn, *args)

    async def _invalid_phase(self, cmd: str, needed: str) -> None:
        await self.bus.emit(
            "error",
            {
                "code": "invalid_phase",
                "msg": f"{cmd}() yalnızca {needed} fazında; mevcut={self.ctx.state.phase.value}",
            },
        )

    async def pause(self) -> None:
        """Eldeki taş yerleştirildikten sonra dur."""
        if self.ctx.state.phase != JobPhase.RUNNING:
            await self._invalid_phase("pause", "running")
            return
        self.ctx.state.phase = JobPhase.PAUSED
        self.ctx.pause_event.clear()
        await self.bus.emit("state", {"phase": "paused", "i": self.ctx.state.index, "total": self.ctx.state.total})

    async def _wait_for_operator(self) -> bool:
        """İşi duraklat, resume() gelene kadar bekle. stop() gelirse False."""
        self.ctx.state.phase = JobPhase.PAUSED
        self.ctx.pause_event.clear()
        await self.bus.emit(
            "state",
            {"phase": "paused", "i": self.ctx.state.index, "total": self.ctx.state.total},
        )
        await self.ctx.pause_event.wait()
        return not self.ctx.stop_requested

    async def resume(self) -> None:
        if self.ctx.state.phase != JobPhase.PAUSED:
            await self._invalid_phase("resume", "paused")
            return
        if self.guide_press("start"):  # hizalamada Devam = uzun basış
            return
        self.ctx.state.phase = JobPhase.RUNNING
        self.ctx.pause_event.set()
        await self.bus.emit("state", {"phase": "running", "i": self.ctx.state.index, "total": self.ctx.state.total})

    async def stop(self) -> None:
        """İşi güvenli durdur.

        Döngüye eldeki taşı bitirmesi için ``stop_timeout_s`` tanır, sonra iptal eder
        ve kafayı güvenli Z'ye alıp vakumu kapatır.
        """
        self.ctx.stop_requested = True
        self.ctx.pause_event.set()  # pause'ta bekliyorsa uyandır
        self.guide_press("stop")
        self.ctx.state.phase = JobPhase.STOPPING
        task = self._task
        if task is None:
            return
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=settings.stop_timeout_s)
        except asyncio.TimeoutError:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
            try:
                await self._do(self._park)
            except Exception:
                pass
            self.ctx.state.phase = JobPhase.IDLE
        except (asyncio.CancelledError, Exception):
            pass

    def _park(self) -> None:
        self.motion.move_to_safe_z()
        self.motion.vacuum_off()

    async def _run_loop(self) -> None:
        # ── Kalibrasyon kontrolü — homography yoksa pick yanlış yere gider ──
        homography = load_homography(self.cal_dir)
        if homography is None:
            self.ctx.state.phase = JobPhase.ERROR
            self.ctx.state.message = (
                "homography.npy yok — kalibrasyon yapın (CalibrationPanel > Homography)"
            )
            await self.bus.emit(
                "error",
                {
                    "code": "calibration_missing",
                    "msg": self.ctx.state.message,
                },
            )
            return

        # ── Vacuum sensör uyarısı — pin yoksa pick başarısı doğrulanamaz ──
        klipper_sensor = settings.firmware == "klipper" and settings.kl_vacuum_sensor
        if settings.vacuum_sensor_pin is None and not klipper_sensor:
            await self.bus.emit(
                "error",
                {
                    "code": "vacuum_sensor_missing",
                    "msg": "vacuum_sensor_pin ayarlı değil — pick başarısı doğrulanamıyor (her zaman True)",
                },
            )

        pose = fabric_align.load_pose(self.cal_dir)
        offset = FabricOffset(pose.dx, pose.dy, pose.theta_deg)
        # Fabric offset yoksa (0,0) döner — place koordinatları kayar.
        # Hard-fail değil ama operatöre uyarı ver.
        if pose == fabric_align.FabricPose():
            await self.bus.emit(
                "error",
                {
                    "code": "fabric_offset_missing",
                    "msg": "fabric_offset.json yok — yerleşim merkeze kayabilir (Kumaş hizalama)",
                },
            )
        i = self.ctx.state.index
        total = len(self.rows)
        empty_retries = 0
        holding = False  # nozülde taş var mı

        try:
            if getattr(self.motion, "streaming", False):
                # Kumaş çizgisi seçildiyse iş, Durdur'a basılana kadar parça parça yinelenir:
                # biten kumaş alınır, lazer sıradaki için 1. referansta bekler.
                repeat = bool(fabric_align.load_contour(self.cal_dir))
                while True:
                    if not await self._run_stream(offset, repeat):
                        return
                    if self.ctx.stop_requested or not repeat:
                        break
                    self.pieces += 1
                    await self.bus.emit("piece_done", {"piece": self.pieces})
                    self.ctx.state.index = 0
                i = total
            while i < total:
                await self.ctx.pause_event.wait()
                if self.ctx.stop_requested:
                    break

                hedef = self.rows[i]
                t0 = time.monotonic()

                # ── PICK (vision) ──────────────────────────────────────────────
                await asyncio.sleep(settings.settling_ms / 1000.0)
                try:
                    frame = await self._do(self.camera.capture)
                except RuntimeError as e:
                    await self.bus.emit(
                        "error",
                        {"code": "camera", "msg": str(e)},
                    )
                    await asyncio.sleep(settings.settling_ms / 1000.0)
                    empty_retries += 1
                    if empty_retries >= settings.empty_stone_retries:
                        self.ctx.state.phase = JobPhase.ERROR
                        self.ctx.state.message = f"camera_capture_failed after {empty_retries} retries: {e}"
                        await self.bus.emit(
                            "error",
                            {"code": "camera", "msg": self.ctx.state.message},
                        )
                        return
                    continue
                # VLM henüz ready değilse detect_all boş liste döner (ai_snapshot_detect
                # içinde ``_ai_status != "ready"`` kontrolü var). Bu durumda job'u
                # PAUSE yapıp operatörü uyar — eski kod boş liste alıp "taş yok" sanıp
                # retry tüketiyordu. ``_ai_status_fn`` module-level referans → testler
                # monkey-patch'leyebilir.
                if _ai_status_fn() != "ready":
                    _get_ai_model_fn()  # Falcon açılışta yüklenmez: ilk ihtiyaçta başlat (idempotent)
                    self.ctx.state.message = (
                        "AI model hazır değil — VLM ısınması bitene kadar bekleyin, sonra resume."
                    )
                    await self.bus.emit(
                        "error",
                        {
                            "code": "ai_not_ready",
                            "msg": self.ctx.state.message,
                        },
                    )
                    if not await self._wait_for_operator():
                        break
                    continue
                # Her VLM çağrısı 1 taş (hızlı). False ise o kutu kapanır,
                # sıradaki tek taş istenir. Limit dolunca bu kare bırakılır.
                live = load_settings()
                stone, rejected = await asyncio.to_thread(
                    seek_pickable_stone,
                    detect_all,
                    frame,
                    self.template,
                    cal_dir=self.cal_dir,
                    skip_limit=live.vlm_false_skip_limit,
                    min_true_confidence=live.pick_min_confidence,
                )

                if stone is None and not rejected:
                    await self.bus.emit("operator_feed_required", {})
                    await asyncio.sleep(settings.settling_ms / 1000.0)
                    empty_retries += 1
                    if empty_retries >= settings.empty_stone_retries:
                        # Retry aşımı: döngüyü durdur + ERROR fazına geç.
                        # Eski davranış "continue" ile aynı satıra sonsuza dek takılıyordu.
                        self.ctx.state.phase = JobPhase.ERROR
                        self.ctx.state.message = (
                            f"no_stone_detected after {empty_retries} retries at row {i}"
                        )
                        await self.bus.emit(
                            "error",
                            {
                                "code": "no_stone_detected",
                                "msg": self.ctx.state.message,
                            },
                        )
                        return
                    continue

                if stone is None:
                    await self.bus.emit(
                        "operator_feed_required",
                        {
                            "reason": "no_true_orientation",
                            "detected": len(rejected),
                            "skipped_false": len(rejected),
                            "orientations": [s.orientation for s in rejected],
                        },
                    )
                    await asyncio.sleep(settings.settling_ms / 1000.0)
                    empty_retries += 1
                    if empty_retries >= settings.empty_stone_retries:
                        self.ctx.state.phase = JobPhase.ERROR
                        self.ctx.state.message = (
                            f"no_true_orientation_stone after {empty_retries} frames "
                            f"at row {i} (skipped_false={len(rejected)})"
                        )
                        await self.bus.emit(
                            "error",
                            {
                                "code": "no_true_orientation_stone",
                                "msg": self.ctx.state.message,
                            },
                        )
                        return
                    continue

                empty_retries = 0
                pick_x, pick_y = stone.robot_x, stone.robot_y

                # Pick Z: taş yüzeyine inmek için kumaş Z + taş kalınlığı
                pick_z_with_thickness = settings.pick_z + hedef.thickness

                picked = False
                max_attempts = settings.vacuum_pick_retries + 1
                for _attempt in range(max_attempts):
                    await self._do(self.motion.move_to_safe_z)
                    await self._do(self.motion.move_xy, pick_x, pick_y)
                    await self._do(self.motion.sync)
                    await self._do(self.motion.move_z, pick_z_with_thickness)
                    await self._do(self.motion.vacuum_on)
                    await self._do(self.motion.dwell, settings.vacuum_on_dwell_s)
                    await self._do(self.motion.move_to_safe_z)
                    if await self._do(self.motion.vacuum_gripped):
                        picked = True
                        break
                    await self._do(self.motion.vacuum_off)
                if not picked:
                    # Aynı satır için pick başarısız: kullanıcı README'ye göre bu
                    # satırı atlayıp devam etmeyi seçebilir, ama art arda çok
                    # satırda aynı hata olursa büyük bir sorun var — sıralı olarak
                    # ``vacuum_pick_failed`` event'lerini gösteriyoruz, sonra ERROR'a
                    # geçiyoruz ki frontend ve kullanıcı durumu net görsün.
                    self.ctx.vacuum_fail_streak += 1
                    await self.bus.emit(
                        "error",
                        {
                            "code": "vacuum_pick_failed",
                            "msg": (
                                f"Vacuum pick failed after {max_attempts} attempts "
                                f"(row {i}, streak {self.ctx.vacuum_fail_streak})"
                            ),
                        },
                    )
                    if self.ctx.vacuum_fail_streak >= settings.vacuum_pick_retries + 1:
                        self.ctx.state.phase = JobPhase.ERROR
                        self.ctx.state.message = (
                            f"Vacuum pick failed {self.ctx.vacuum_fail_streak} satır üst üste"
                        )
                        await self.bus.emit(
                            "error",
                            {
                                "code": "vacuum_pick_failed",
                                "msg": self.ctx.state.message,
                            },
                        )
                        return
                    continue
                # Başarılı pick → streak'i sıfırla
                holding = True
                self.ctx.vacuum_fail_streak = 0

                # ── ROTATE ─────────────────────────────────────────────────────
                # delta_c = CSV target_angle − vision stone.angle
                delta_c = shortest_delta_c(hedef.target_angle + offset.theta_deg, stone.angle)
                if abs(delta_c) > 0.5:
                    await self._do(self.motion.rotate_c, delta_c)

                # ── GLUE ───────────────────────────────────────────────────────
                # P2-A8: reserve_cell + commit pattern. Eski ``next_cell`` cursor'u
                # motion başarısından ÖNCE ilerletiyordu — motion fail olursa
                # gap oluşuyordu. Şimdi: reserve (no advance) → motion → commit.
                try:
                    glue_cell_num = self.glue.cursor + 1
                    gx, gy, gz = self.glue.reserve_cell()
                    await self.bus.emit(
                        "glue_cell",
                        {"cell": glue_cell_num, "x": gx, "y": gy},
                    )
                except GlueSheetExhausted:
                    # Levha bitti: operatörün reset + WS resume yapması gerekiyor
                    # (README §10). Eski kod ``pause_event.wait()`` sonrası tekrar
                    # ``next_cell()`` çağırıyordu; bu, reset yapılmadan resume
                    # gelirse sonsuz tükenme döngüsü yaratıyordu. Şimdi:
                    #   1. exhausted event'i yayınla, faz = paused
                    #   2. resume gelene kadar bekle
                    #   3. tekrar dene — başarısızsa ERROR'a geç (sonsuz döngü yok)
                    await self.bus.emit("glue_sheet_exhausted", {})
                    if not await self._wait_for_operator():
                        break
                    try:
                        glue_cell_num = self.glue.cursor + 1
                        gx, gy, gz = self.glue.reserve_cell()
                        await self.bus.emit(
                            "glue_cell",
                            {"cell": glue_cell_num, "x": gx, "y": gy},
                        )
                    except GlueSheetExhausted:
                        # Operatör levhayı değiştirmemiş/reset etmemiş — ERROR'a düş.
                        self.ctx.state.phase = JobPhase.ERROR
                        self.ctx.state.message = (
                            "GlueSheetExhausted persists after resume; "
                            "POST /api/glue_sheet/reset gerekli"
                        )
                        await self.bus.emit(
                            "error",
                            {
                                "code": "glue_sheet_exhausted",
                                "msg": self.ctx.state.message,
                            },
                        )
                        await self._do(self.motion.vacuum_off)
                        return

                await self._do(self.motion.move_xy, gx, gy)
                await self._do(self.motion.sync)
                # Glue Z: yapışkan levha yüzeyi + taş kalınlığı (taş kafada, altı yapışkana değmeli)
                glue_z_with_thickness = gz + hedef.thickness
                await self._do(self.motion.move_z, glue_z_with_thickness)
                await self._do(self.motion.dwell, settings.glue_dwell_s)
                await self._do(self.motion.move_to_safe_z)
                # P2-A8: motion başarılı → hücreyi commit et (cursor advance + save).
                self.glue.commit()

                # ── PLACE ──────────────────────────────────────────────────────
                rx, ry = fabric_to_robot(hedef.target_x, hedef.target_y, offset)
                # Place Z: taşı bırakmak için kumaş Z + taş kalınlığı (taş kafada, nozzle altında)
                place_z_with_thickness = settings.place_z + hedef.thickness
                await self._do(self.motion.move_xy, rx, ry)
                await self._do(self.motion.sync)
                await self._do(self.motion.move_z, place_z_with_thickness)
                await self._do(self.motion.vacuum_off)
                holding = False
                await self._do(self.motion.dwell, settings.vacuum_off_dwell_s)
                await self._do(self.motion.move_to_safe_z)

                await self._do(self.motion.rotate_c_to, 0)
                await self._do(self.motion.sync)

                i += 1
                self.ctx.state.index = i
                took_ms = int((time.monotonic() - t0) * 1000)
                await self.bus.emit("placed", {"i": i, "took_ms": took_ms})
                await self.bus.emit(
                    "state",
                    {"phase": "running", "i": i, "total": total},
                )

            if not self.ctx.stop_requested:
                await self._do(self.motion.home)
                self.ctx.state.phase = JobPhase.COMPLETE
                await self.bus.emit("job_complete", {})
            else:
                if holding:
                    await self._do(self._park)
                # E-stop fazı ERROR yapar; onu IDLE ile ezme.
                if self.ctx.state.phase != JobPhase.ERROR:
                    self.ctx.state.phase = JobPhase.IDLE
        except MotionHalted:
            # E-stop: M410 zaten gönderildi, faz ve olayı E-stop işleyicisi yazar.
            self.ctx.state.phase = JobPhase.ERROR
        except Exception as e:
            self.ctx.state.phase = JobPhase.ERROR
            self.ctx.state.message = str(e)
            await self.bus.emit("error", {"code": "runtime_error", "msg": str(e)})
            # Güvenlik: exception sonrası robot güvensiz konumda kalabilir
            # (vakum açık, Z aşağıda, vs.). emergency_stop() vakumu kapatır +
            # M410 gönderir. Bu olmadan taş havada asılı kalabilir (P1-9).
            try:
                if self.motion is not None:
                    await self._do(self.motion.emergency_stop)
            except Exception:
                pass

    # ── Kesintisiz çevrim (Klipper) ────────────────────────────────────────
    # Bir taş iki parça hareketle taşınır: "al + yapıştırıcıya uç" ve "bas + yerleştir".
    # İkinci parça, birincisi bitmeden kuyruğa girer; kafa hiç beklemez. Sıradaki taşın
    # fotoğrafı ve tespiti kafa kumaştayken yapılır.

    async def _fail(self, code: str, msg: str) -> None:
        self.ctx.state.phase = JobPhase.ERROR
        self.ctx.state.message = msg
        await self.bus.emit("error", {"code": code, "msg": msg})

    async def _see_stone(self, not_before: float, need: int, row: PlacementRow) -> Stone | None:
        """Kamera önü açıkken bir düz taş bul. None: iş durdu ya da hata yazıldı.

        ``need``: bu türden daha kaç taş konacak. ``row``: sıradaki yer (türün boyu ve simetrisi).
        """
        look = functools.partial(
            detect_all,
            is_symmetric=None if row.period is None else row.period != 360,
            thickness=row.thickness,
        )
        retries = 0
        head = (settings.kl_purge_x, settings.kl_purge_y)  # tepsinin kumaş tarafı
        while not self.ctx.stop_requested:
            if _ai_status_fn() != "ready":
                _get_ai_model_fn()
                self.ctx.state.message = (
                    "AI model hazır değil — VLM ısınması bitene kadar bekleyin, sonra resume."
                )
                await self.bus.emit("error", {"code": "ai_not_ready", "msg": self.ctx.state.message})
                if not await self._wait_for_operator():
                    return None
                continue
            retries += 1
            last = retries >= settings.empty_stone_retries
            await asyncio.sleep(max(0.0, not_before - time.monotonic()))
            try:
                frame = await self._do(
                    self.camera.capture_after, not_before + settings.kl_camera_latency_s
                )
            except RuntimeError as e:
                await self.bus.emit("error", {"code": "camera", "msg": str(e)})
                if last:
                    await self._fail("camera", f"camera_capture_failed after {retries} retries: {e}")
                    return None
                not_before = time.monotonic() + settings.settling_ms / 1000.0
                continue
            if wrong := frame_size_error(self.cal_dir, frame.shape):
                await self._fail("camera_size", wrong)
                return None
            wrong_size: list[Stone] = []
            live = load_settings()
            if settings.detector == "yolo":
                # Tek çıkarım bütün taşları verir; düz olanlardan kumaşa en yakını alınır.
                limit = max(12, settings.kl_feed_below)
                found = await self._do(
                    lambda: look(frame, self.template, cal_dir=self.cal_dir, max_stones=limit)
                )
                reachable = [s for s in found if pickable_place(s.robot_x, s.robot_y)]
                fits = [s for s in reachable if size_matches(s, row, live.pick_size_tolerance)]
                wrong_size = [
                    s for s in reachable if s not in fits and is_face_up(s, live.pick_min_confidence)
                ]
                stone = select_stone_to_pick(
                    fits, head, min_true_confidence=live.pick_min_confidence
                )
                # Gerekenden fazlasını dökme: tür bitince tepside az taş kalsın.
                self._feed = len(found) < min(settings.kl_feed_below, 2 * need)
                rejected = [] if stone else found
            else:
                self._feed = False
                stone, rejected = await self._do(
                    lambda: seek_pickable_stone(
                        look, frame, self.template, cal_dir=self.cal_dir,
                        skip_limit=live.vlm_false_skip_limit,
                        min_true_confidence=live.pick_min_confidence,
                    )
                )
                if stone is not None and not pickable_place(stone.robot_x, stone.robot_y):
                    stone, rejected = None, [*rejected, stone]
            if stone is not None:
                return stone
            feed = settings.kl_feed_below > 0 and (self._feed or not rejected)
            if not last and (feed or (rejected and settings.kl_tap_long)):
                # Düz taş yok: tepsiyi zıplat, azsa hazneden taş akıt, yeniden bak.
                not_before = await self._do(self.motion.stir_tray, feed)
                continue
            # Hazne boş ya da karıştırmak yetmedi: işi bozma, taş dökülmesini bekle.
            reason: dict = {"reason": "no_true_orientation", "detected": len(rejected)} if rejected else {}
            if wrong_size:
                seen = wrong_size[0].size_mm or (0.0, 0.0)
                reason = {
                    "reason": "wrong_size",
                    "seen": [round(v, 1) for v in seen],
                    "want": [round(row.length, 1), round(row.width, 1)],
                }
            await self.bus.emit("operator_feed_required", reason)
            if not await self._wait_for_operator():
                return None
            retries = 0
            not_before = time.monotonic()
        return None

    async def _confirm(self, row: int, t_glue: float, t_placed: float, prev_end: float) -> None:
        """Sayaçları kuyruğa girince değil, hareket gerçekten bitince ilerlet."""
        await asyncio.sleep(max(0.0, t_glue - time.monotonic()))
        self.glue.commit()
        await asyncio.sleep(max(0.0, t_placed - time.monotonic()))
        self.ctx.state.index = row + 1
        await self.bus.emit(
            "placed", {"i": row + 1, "took_ms": int((t_placed - prev_end) * 1000)}
        )
        if self.ctx.state.phase == JobPhase.RUNNING:
            await self.bus.emit(
                "state", {"phase": "running", "i": row + 1, "total": len(self.rows)}
            )

    async def _glue_ready(self) -> bool:
        """Taşı almadan önce şırıngada yapıştırıcı kaldı mı bak; bittiyse operatörü bekle."""
        if self.glue.remaining() > 0:
            return True
        await self.bus.emit("glue_sheet_exhausted", {})
        if not await self._wait_for_operator():
            return False
        if self.glue.remaining() > 0:
            return True
        await self._fail(
            "glue_sheet_exhausted",
            "GlueSheetExhausted persists after resume; POST /api/glue_sheet/reset gerekli",
        )
        return False

    async def _guide_fabric(self) -> FabricOffset | None:
        """Lazerle referansları sırayla göster; operatör uzun basınca kumaşın yerini döndür.

        Kısa basış sıradaki noktaya geçer, sondan sonra başa döner. Uzun basış ancak bütün
        noktalar gösterildikten sonra başlatır. Durdurulursa None.
        """
        contour = fabric_align.load_contour(self.cal_dir)
        out = fabric_align.outside(contour, [(r.target_x, r.target_y) for r in self.rows])
        if out:
            raise ValueError(f"{out} taş kumaşın dış çizgisinin dışında kalıyor; tasarımı kontrol edin")
        pose = fabric_align.load_pose(self.cal_dir)
        refs = [pose.apply(*p) for p in fabric_align.load_refs(self.cal_dir)]
        for k, p in enumerate(refs):
            if not self.motion.laser_reaches(*p):
                raise ValueError(f"Lazer {k + 1}. referans noktasına yetişmiyor; başka nokta seçin")
        self.ctx.state.phase = JobPhase.PAUSED
        self.ctx.pause_event.clear()
        await self.bus.emit(
            "state", {"phase": "paused", "i": self.ctx.state.index, "total": self.ctx.state.total}
        )
        while not self._guide.empty():
            self._guide.get_nowait()
        shown = 0
        watch = asyncio.create_task(self._watch_button())
        try:
            while True:
                at = shown % len(refs)
                ready = shown >= len(refs) - 1
                self.guide = {"step": at, "total": len(refs), "ready": ready}
                await self._do(self.motion.point_at, *refs[at])
                await self.bus.emit("fabric_guide", {**self.guide, "piece": self.pieces + 1})
                while (press := await self._guide.get()) == "start" and not ready:
                    if self.ctx.stop_requested:
                        return None
                    await self.bus.emit("fabric_not_ready", {"left": len(refs) - 1 - shown})
                if isinstance(press, Exception):
                    raise press
                if self.ctx.stop_requested:
                    return None
                if press == "start":
                    break
                shown += 1
        finally:
            self.guide = None
            watch.cancel()
            if not self.ctx.stop_requested:
                await self._do(self.motion.laser, False)
        self.ctx.state.phase = JobPhase.RUNNING
        self.ctx.pause_event.set()
        await self.bus.emit(
            "state", {"phase": "running", "i": self.ctx.state.index, "total": self.ctx.state.total}
        )
        return FabricOffset(pose.dx, pose.dy, pose.theta_deg)

    def guide_press(self, press: str) -> bool:
        """Ekrandan gelen basış: ``next`` ya da ``start``. Hizalama beklenmiyorsa False."""
        if self.guide is None:
            return False
        self._guide.put_nowait(press)
        return True

    async def _watch_button(self) -> None:
        """Onay butonunu izle. Önceden basılı kalan buton sayılmaz: önce bırakılmalı."""
        if not settings.kl_confirm_button:
            return
        try:
            while await self._do(self.motion.confirm_pressed):
                await asyncio.sleep(0.05)
            while True:
                while not await self._do(self.motion.confirm_pressed):
                    await asyncio.sleep(0.05)
                t0, long = time.monotonic(), False
                while await self._do(self.motion.confirm_pressed):
                    if not long and time.monotonic() - t0 >= settings.kl_confirm_hold_s:
                        long = True
                        self._guide.put_nowait("start")
                    await asyncio.sleep(0.05)
                if not long:
                    self._guide.put_nowait("next")
        except Exception as e:
            self._guide.put_nowait(e)

    def _left_of_type(self) -> list[int]:
        """Her satır için: o satırdan itibaren aynı türden art arda kaç taş var."""
        left = [1] * len(self.rows)
        for k in range(len(self.rows) - 2, -1, -1):
            if self.rows[k].type_key == self.rows[k + 1].type_key:
                left[k] = left[k + 1] + 1
        return left

    async def _ask_for_type(self, i: int, count: int, *, change: bool) -> None:
        name, thickness = self.rows[i].type_key
        await self.bus.emit(
            "stone_load_required",
            {"stone_type": name or f"{thickness:g} mm taş", "count": count,
             "thickness": thickness, "change": change},
        )

    async def _pick(
        self, stone: Stone, row: PlacementRow, angle: float, to: tuple[float, float]
    ) -> bool:
        for _ in range(settings.vacuum_pick_retries + 1):
            t_lift, _ = await self._do(
                self.motion.pick_and_carry, stone.robot_x, stone.robot_y, row.thickness, angle, to
            )
            if settings.kl_vacuum_sensor:
                await asyncio.sleep(max(0.0, t_lift - time.monotonic()))
            if await self._do(self.motion.vacuum_gripped):
                return True
            await self._do(self.motion.drop_back, stone.robot_x, stone.robot_y)
        return False

    async def _run_stream(self, offset: FabricOffset, guided: bool = False) -> bool:
        """True: normal bitti ya da durduruldu. False: hata durumu yazıldı."""
        if not guided:  # hizalamada kafa doğruca 1. referansa gider
            await self._do(self.motion.park)
        else:
            try:
                placed = await self._guide_fabric()
            except ValueError as e:
                await self._fail("fabric", str(e))
                return False
            if placed is None:
                return True
            offset = placed
        targets = [fabric_to_robot(r.target_x, r.target_y, offset) for r in self.rows]
        try:
            for thickness in {r.thickness for r in self.rows}:
                self.motion.check_reach(targets, thickness)
        except ValueError as e:
            await self._fail("unreachable", str(e))
            return False
        left = self._left_of_type()
        await self._do(self.motion.begin_job)
        confirm: asyncio.Task | None = None
        i, t_end = self.ctx.state.index, time.monotonic()
        await self._ask_for_type(i, left[i], change=False)
        see = asyncio.create_task(self._see_stone(time.monotonic(), left[i], self.rows[i]))
        try:
            while i < len(self.rows):
                if not self.ctx.pause_event.is_set() or self.glue.remaining() <= 1:
                    # Sayaç güncel olsun: son taşın bitmesini bekle.
                    if confirm is not None:
                        await confirm
                    await self.ctx.pause_event.wait()
                    if self.ctx.stop_requested:
                        break
                    if not await self._glue_ready():
                        return self.ctx.stop_requested
                stone = await see
                if self.ctx.stop_requested:
                    break
                if stone is None:
                    return False
                if not self.ctx.pause_event.is_set():
                    see = asyncio.create_task(self._see_stone(time.monotonic(), left[i], self.rows[i]))
                    continue
                row, (x, y) = self.rows[i], targets[i]
                period = 360 if row.period is None else row.period
                angle = shortest_delta_c(row.target_angle + offset.theta_deg, stone.angle, period)
                if not await self._pick(stone, row, angle, (x, y)):
                    self.ctx.vacuum_fail_streak += 1
                    streak = self.ctx.vacuum_fail_streak
                    msg = f"Vacuum pick failed (row {i}, streak {streak})"
                    if streak >= settings.vacuum_pick_retries + 1:
                        await self._fail("vacuum_pick_failed", msg)
                        return False
                    await self.bus.emit("error", {"code": "vacuum_pick_failed", "msg": msg})
                    # Kafa tepsinin üstünde: önünü açmadan yeni kare alınamaz.
                    await self._do(self.motion.move_to_safe_z)
                    await self._do(self.motion.move_xy, *targets[i])
                    clear = await self._do(self._flush_clock)
                    see = asyncio.create_task(self._see_stone(clear, left[i], self.rows[i]))
                    continue
                self.ctx.vacuum_fail_streak = 0
                if confirm is not None:
                    await confirm
                await self.bus.emit(
                    "glue_cell",
                    {"cell": self.glue.cursor + 1, "x": round(x, 2), "y": round(y, 2)},
                )
                prev_end, feed = t_end, self._feed
                t_glue, t_seen, t_end = await self._do(
                    lambda: self.motion.glue_and_place(x, y, row.thickness, feed=feed)
                )
                confirm = asyncio.create_task(self._confirm(i, t_glue, t_end, prev_end))
                i += 1
                if i < len(self.rows):
                    if self.rows[i].type_key != row.type_key:
                        await confirm
                        await self._ask_for_type(i, left[i], change=True)
                        if not await self._wait_for_operator():
                            break
                        t_seen = t_end = time.monotonic()
                    see = asyncio.create_task(self._see_stone(t_seen, left[i], self.rows[i]))
            if confirm is not None:
                await confirm
            return True
        finally:
            for t in (see, confirm):
                if t is not None and not t.done():
                    t.cancel()

    def _flush_clock(self) -> float:
        self.motion.dwell(0.001)
        return self.motion.print_clock()

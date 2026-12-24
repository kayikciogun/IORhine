"""Hareket, E-stop, duraklatma ve kamera-robot dönüşümü regresyon testleri."""

from __future__ import annotations

import asyncio
import math
import threading
import time

import cv2
import numpy as np
import pytest

from app.config.settings import settings
from app.glue_sheet.controller import GlueSheet
from app.motion.controller import MotionController, parse_sensor_state
from app.motion.gcode_driver import GcodeDriver, MarlinError, MotionHalted
from app.motion.mock_driver import MockSerial
from app.runtime.csv_loader import PlacementRow
from app.runtime.events import EventBus
from app.runtime.job_runner import JobRunner
from app.runtime.state import JobPhase, RuntimeContext
from app.vision.ai_detect import Stone
from app.vision.calibration import (
    HomographyCalibrationError,
    calibrate_homography_from_frame,
    pixel_angle_to_robot,
    pixel_to_robot,
)


class SilentSerial(MockSerial):
    """``silent`` komutlarına ``ok`` göndermez: hareketi süren kart gibi."""

    def __init__(self, *silent: str) -> None:
        super().__init__()
        self.silent = silent
        self.waiting = threading.Event()

    def write(self, data: bytes) -> int:
        n = super().write(data)
        if data.decode().split()[0] in self.silent:
            self._pending.clear()
            self.waiting.set()
        return n

    def readline(self) -> bytes:
        if not self._pending:
            time.sleep(0.005)
        return super().readline()


def _controller(ser: MockSerial | None = None, axis: str = "A") -> MotionController:
    return MotionController(GcodeDriver.from_serial(ser or MockSerial()), rotation_axis=axis)


def _angles(mc: MotionController) -> list[float]:
    """G90'da işlemcinin gideceği A konumları."""
    return [float(w.split()[1][1:]) for w in mc.driver.ser.written if w.startswith("G1 A")]


# ── Dönüş ekseni ───────────────────────────────────────────────────────


def test_a_axis_sends_accumulated_absolute_target():
    mc = _controller()
    mc.home()
    mc.rotate_c(30)
    mc.rotate_c(40)
    mc.rotate_c(-50)
    assert _angles(mc) == [30.0, 70.0, 20.0]
    assert mc.c_pos == 20.0


def test_a_axis_rotate_to_takes_short_way_and_ends_on_target():
    mc = _controller()
    mc.home()
    mc.rotate_c(-90)
    mc.rotate_c_to(180)
    assert _angles(mc)[-1] % 360 == 180.0
    assert abs(_angles(mc)[-1] - -90.0) <= 180.0
    mc.rotate_c_to(0)
    assert _angles(mc)[-1] % 360 == 0.0


def test_e_axis_still_relative():
    mc = _controller(axis="E")
    mc.home()
    mc.rotate_c(30)
    mc.rotate_c(40)
    written = mc.driver.ser.written
    assert [w.split()[1] for w in written if w.startswith("G1 E")] == ["E30.000", "E40.000"]
    assert "M83" in written


# ── E-stop ─────────────────────────────────────────────────────────────


def test_estop_interrupts_blocked_move_without_waiting():
    ser = SilentSerial("M400")
    mc = _controller(ser)
    errors: list[Exception] = []

    def _move():
        try:
            mc.move_z(1.0)
        except Exception as e:
            errors.append(e)

    th = threading.Thread(target=_move)
    th.start()
    assert ser.waiting.wait(1.0)
    n = len(ser.written)
    t0 = time.monotonic()
    mc.emergency_stop()
    assert time.monotonic() - t0 < 0.1
    th.join(1.0)
    assert not th.is_alive()
    assert ser.written[n:] == ["M410", "M107"]  # önce dur; M400 yok
    assert isinstance(errors[0], MotionHalted)


def test_estop_blocks_motion_until_home():
    mc = _controller()
    mc.home()
    mc.emergency_stop()
    n = len(mc.driver.ser.written)
    with pytest.raises(MotionHalted):
        mc.move_xy(1, 2)
    assert len(mc.driver.ser.written) == n
    mc.home()
    mc.move_xy(1, 2)


def test_driver_joins_line_split_by_read_timeout():
    ser = MockSerial()
    driver = GcodeDriver.from_serial(ser)
    chunks = [b"X:1.", b"", b"50 Y:2\n", b"o", b"k\n"]
    ser.readline = lambda: chunks.pop(0)  # type: ignore[method-assign]
    assert driver.send("M114") == ["X:1.50 Y:2", "ok"]


# ── Vakum sensörü ──────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("PIN: 13 Port: B7 Input  = 1 ok", True),
        ("PIN: 13 Port: B7 Input  = 0 ok", False),
        ("// vacuum: PRESSED", True),
        ("// vacuum: RELEASED", False),
        ("ok", None),
    ],
)
def test_parse_sensor_state(text, expected):
    assert parse_sensor_state(text) is expected


def test_vacuum_sensor_never_writes_pin_and_reports_unreadable(monkeypatch):
    monkeypatch.setattr(settings, "vacuum_sensor_pin", 13)
    mc = _controller()
    with pytest.raises(MarlinError, match="okunamadı"):
        mc.vacuum_gripped()
    assert not any(w.startswith("M42") for w in mc.driver.ser.written)


# ── İş döngüsü ─────────────────────────────────────────────────────────


class _Camera:
    def open(self) -> None: ...

    def capture(self) -> np.ndarray:
        return np.zeros((8, 8, 3), dtype=np.uint8)


def _runner(monkeypatch, cal_dir, rows=1, glue_cells=4, ser=None) -> tuple[JobRunner, list]:
    import app.runtime.job_runner as jr

    monkeypatch.setattr(settings, "settling_ms", 0)
    np.save(cal_dir / "homography.npy", np.eye(3))
    stone = Stone(x=10, y=20, angle=0, score=0.9, area=100, robot_x=10, robot_y=20,
                  orientation="true", orientation_confidence=0.95)
    monkeypatch.setattr(jr, "detect_all", lambda *a, **k: [stone])
    events: list = []
    bus = EventBus()

    async def _record(payload):
        events.append(payload)

    bus.subscribe(_record)
    runner = JobRunner(
        ctx=RuntimeContext(), bus=bus, motion=_controller(ser),
        glue=GlueSheet(glue_cells, 1, (0.0, 0.0), 20.0, 0.0), camera=_Camera(),  # type: ignore[arg-type]
        template=None,  # type: ignore[arg-type]
        rows=[PlacementRow(i, 10.0 + i, 20.0, 15.0, "T") for i in range(rows)],
        cal_dir=cal_dir,
    )
    runner.ctx.state.phase = JobPhase.READY
    return runner, events


async def _until(cond, timeout=3.0):
    t0 = time.monotonic()
    while not cond():
        assert time.monotonic() - t0 < timeout, "koşul oluşmadı"
        await asyncio.sleep(0.005)


async def test_glue_exhausted_waits_then_continues_after_reset(monkeypatch, tmp_cal_dir):
    runner, _ = _runner(monkeypatch, tmp_cal_dir, rows=2, glue_cells=1)
    await runner.start()
    await _until(lambda: runner.ctx.state.phase == JobPhase.PAUSED)
    await asyncio.sleep(0.1)
    assert not runner._task.done()  # resume gelmeden ilerlemez
    runner.glue.reset()
    await runner.resume()
    await asyncio.wait_for(runner._task, 3)
    assert runner.ctx.state.phase == JobPhase.COMPLETE


async def test_ai_not_ready_pauses_once(monkeypatch, tmp_cal_dir):
    import app.runtime.job_runner as jr

    status = {"v": "loading"}
    monkeypatch.setattr(jr, "_ai_status_fn", lambda: status["v"])
    monkeypatch.setattr(jr, "_get_ai_model_fn", lambda: None)
    runner, events = _runner(monkeypatch, tmp_cal_dir)
    await runner.start()
    await _until(lambda: runner.ctx.state.phase == JobPhase.PAUSED)
    await asyncio.sleep(0.1)
    assert sum(e.get("data", {}).get("code") == "ai_not_ready" for e in events) == 1
    status["v"] = "ready"
    await runner.resume()
    await asyncio.wait_for(runner._task, 3)
    assert runner.ctx.state.phase == JobPhase.COMPLETE


async def test_stop_while_paused_places_nothing(monkeypatch, tmp_cal_dir):
    runner, events = _runner(monkeypatch, tmp_cal_dir, rows=5)
    await runner.start()
    await runner.pause()
    await _until(lambda: runner.ctx.state.index == 1 or not runner.ctx.pause_event.is_set())
    await asyncio.sleep(0.2)
    placed = runner.ctx.state.index
    await runner.stop()
    assert runner.ctx.state.index == placed <= 1
    assert runner.ctx.state.phase == JobPhase.IDLE


async def test_event_loop_stays_free_and_estop_cuts_running_job(monkeypatch, tmp_cal_dir):
    ser = SilentSerial("M400")
    runner, _ = _runner(monkeypatch, tmp_cal_dir, ser=ser)
    await runner.start()
    # Hareket "sürerken" (M400 cevapsız) event loop bu satırları çalıştırabiliyor.
    await _until(ser.waiting.is_set)
    runner.ctx.stop_requested = True
    runner.motion.emergency_stop()
    await asyncio.wait_for(runner._task, 1)
    assert runner.ctx.state.phase == JobPhase.ERROR
    assert ser.written[-2:] == ["M410", "M107"]


async def test_mixed_stone_heights_are_rejected():
    from app.services import services

    csv = "id,target_x,target_y,target_angle,shape_id,thickness\n0,1,1,0,A,2\n1,2,2,0,B,3\n"
    with pytest.raises(ValueError, match="birden fazla taş türü"):
        await services.load_job(csv, None)
    assert services.motion is None  # donanıma dokunmadan reddeder


# ── Kamera → robot ─────────────────────────────────────────────────────

COLS, ROWS, SQ = 9, 6, 10.0


def _scene(board_deg: float):
    """Satranç tahtası görüntüsü ve gerçek pixel→robot dönüşümü.

    Kamera üstten bakar: görüntüde y aşağı, robotta y yukarı (yansıma); biraz perspektifli.
    """
    ppm = 4.0  # robot mm başına piksel
    robot_to_px = np.array([[ppm, 0, 40], [0, -ppm, 640], [0, 4e-5, 1.0]])
    a = math.radians(board_deg)
    rot = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
    # tahta yerel: x sağa, y yukarı; ilk kare (-SQ,-SQ)
    origin = np.array([45.0, 45.0])
    img = np.full((720, 720, 3), 255, np.uint8)
    for i in range(COLS + 1):
        for j in range(ROWS + 1):
            if (i + j) % 2:
                continue
            q = np.array([[i, j], [i + 1, j], [i + 1, j + 1], [i, j + 1]], float) * SQ - SQ
            p = cv2.perspectiveTransform((q @ rot.T + origin)[None], robot_to_px)[0]
            cv2.fillPoly(img, [np.round(p * 16).astype(np.int32)], (0, 0, 0), cv2.LINE_AA, 4)
    w, h = (COLS - 1) * SQ, (ROWS - 1) * SQ
    corners = {k: tuple(np.array(v) @ rot.T + origin)
               for k, v in {"tl": (0, h), "tr": (w, h), "bl": (0, 0)}.items()}
    return img, corners, np.linalg.inv(robot_to_px)


@pytest.mark.parametrize("deg", [0.0, 12.0, -15.0])
def test_calibration_maps_pixels_to_robot_frame(deg):
    img, c, true_h = _scene(deg)
    h, err = calibrate_homography_from_frame(img, COLS, ROWS, SQ, (c["tl"], c["tr"], c["bl"]))
    assert err < 0.1
    for u, v in [(250, 250), (400, 300), (300, 420)]:
        assert np.allclose(pixel_to_robot(u, v, h), pixel_to_robot(u, v, true_h), atol=0.15)


@pytest.mark.parametrize("robot_deg", [0.0, 30.0, 60.0, 135.0, 250.0])
def test_stone_angle_is_converted_to_robot_frame(robot_deg):
    _, _, true_h = _scene(0.0)
    px_h = np.linalg.inv(true_h)
    a = math.radians(robot_deg)
    p0 = np.array([80.0, 70.0])
    p = np.array([[p0, p0 + 0.5 * np.array([math.cos(a), math.sin(a)])]])
    (u, v), (u2, v2) = cv2.perspectiveTransform(p, px_h)[0]
    image_deg = math.degrees(math.atan2(v2 - v, u2 - u))
    got = pixel_angle_to_robot(u, v, image_deg, true_h)
    assert abs((got - robot_deg + 180) % 360 - 180) < 0.2


def test_calibration_rejects_swapped_points():
    img, c, _ = _scene(0.0)
    with pytest.raises(HomographyCalibrationError, match="uyuşmuyor"):
        calibrate_homography_from_frame(img, COLS, ROWS, SQ, (c["bl"], c["tr"], c["tl"]))

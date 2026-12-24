"""Kamera açılışı, kalibrasyon, tepsi sınırı, taş yüksekliği ve boy denetimi."""

from __future__ import annotations

import asyncio
import time

import cv2
import numpy as np
import pytest
from test_klipper_cycle import _runner, _until

import app.runtime.camera as camera_mod
import app.runtime.job_runner as jr
from app.config.settings import settings
from app.runtime.camera import Camera
from app.runtime.camera_sources import CameraSourceConfig
from app.runtime.csv_loader import PlacementRow, parse_placement_csv
from app.runtime.state import JobPhase
from app.vision import calibration as cal
from app.vision.ai_detect import Stone, detect_all


# ── Kamera ─────────────────────────────────────────────────────────────
class _Source:
    opened: list[_Source] = []
    frame = np.full((8, 8, 3), 90, np.uint8)
    size = None

    def __init__(self) -> None:
        self.alive = False

    def open(self) -> None:
        time.sleep(0.05)
        self.alive = True
        _Source.opened.append(self)

    def read(self):
        time.sleep(0.005)
        return (True, self.frame) if self.alive else (False, None)

    def close(self) -> None:
        self.alive = False


@pytest.fixture
def cam(monkeypatch):
    _Source.opened = []

    def _create(cfg, *, mock_hardware=False, size=None):
        _Source.size = size
        return _Source()

    monkeypatch.setattr(camera_mod, "create_frame_source", _create)
    monkeypatch.setattr(settings, "camera_idle_fps", 200.0)
    c = Camera(CameraSourceConfig("usb", "0"))
    yield c
    c.close()


def test_camera_opens_once_and_asks_for_the_set_resolution(cam):
    cam.open()
    cam.capture_ready()
    cam.open()  # iş hazırlanırken yeniden çağrılır; canlı kamera kapanmamalı
    time.sleep(0.2)
    assert len(_Source.opened) == 1
    assert _Source.size == (settings.camera_width, settings.camera_height)


def test_changing_camera_opens_the_new_one_once(cam):
    cam.open()
    cam.capture_ready()
    cam.select_source(CameraSourceConfig("usb", "1"), deferred=False)
    cam.open()
    time.sleep(0.2)
    assert len(_Source.opened) == 2 and not _Source.opened[0].alive


def test_unplugged_camera_is_not_live(cam, monkeypatch):
    monkeypatch.setattr(camera_mod, "STALE_S", 0.1)
    cam.open()
    cam.capture_ready()
    monkeypatch.setattr(_Source, "open", lambda self: (_ for _ in ()).throw(RuntimeError("yok")))
    _Source.opened[0].alive = False
    time.sleep(0.4)
    assert not cam.is_live
    with pytest.raises(RuntimeError):
        cam.capture()


# ── Kalibrasyon ────────────────────────────────────────────────────────
async def test_calibration_works_right_after_the_camera_opens(cam, monkeypatch, tmp_cal_dir):
    from app.api import calibration as api

    sq = 60
    board = np.full((720, 1280, 3), 255, np.uint8)
    for r in range(7):
        for c in range(10):
            if (r + c) % 2 == 0:
                board[100 + r * sq:100 + (r + 1) * sq, 200 + c * sq:200 + (c + 1) * sq] = 0
    monkeypatch.setattr(_Source, "frame", board)
    monkeypatch.setattr(settings, "calibration_dir", tmp_cal_dir)
    monkeypatch.setattr(api.services, "camera", cam)
    res = await api.calibrate_homography(api.HomographyCalibBody(
        chessboard_cols=9, chessboard_rows=6, square_size_mm=12,
        robot_top_left=(10, -590), robot_top_right=(106, -590), robot_bottom_left=(10, -650), board_mm=3,
    ))
    assert res["ok"] and res["reprojection_error_mm"] < 0.1
    assert cal.load_homography_info(tmp_cal_dir) == {"width": 1280, "height": 720, "board_mm": 3.0}
    assert cal.frame_size_error(tmp_cal_dir, (720, 1280, 3)) is None
    assert "640×480" in cal.frame_size_error(tmp_cal_dir, (480, 640, 3))


# ── Taşın yeri ve boyu ─────────────────────────────────────────────────
def test_height_and_size_are_measured_in_the_tray(monkeypatch, tmp_cal_dir):
    """İğne deliği kamera modeliyle çizilen yüksek taş, gerçek yerinde ve boyunda bulunmalı."""
    below, f, board = np.array([67.0, -650.0]), 1287.0, 3.0
    plane, top = settings.kl_tray_z + board, settings.kl_tray_z + 2.0  # 4 mm taşın ortası

    def px(p, z):
        d = (np.asarray(p, float) - below) * f / (settings.kl_camera_z - z)
        return np.c_[959.5 + d[:, 0], 539.5 - d[:, 1]]

    grid = np.array([(x, y) for x in (20, 60, 110) for y in (-700, -650, -600)], float)
    h, _ = cv2.findHomography(px(grid, plane), grid)
    cal.save_homography(tmp_cal_dir, h, (1080, 1920, 3), board)
    a = np.linspace(0, 2 * np.pi, 60, endpoint=False)
    outline = np.c_[115 + 5 * np.cos(a), -600 + 2.5 * np.sin(a)]
    c = px(outline, top)
    obj = {"cx": c[:, 0].mean(), "cy": c[:, 1].mean(), "angle": 0.0, "score": 0.9, "contour": c.tolist()}
    monkeypatch.setattr("app.vision.ai_detect.ai_snapshot_detect", lambda *_a, **_k: ([obj], None, ""))
    frame = np.zeros((1080, 1920, 3), np.uint8)
    fixed = detect_all(frame, None, cal_dir=tmp_cal_dir, thickness=4.0)[0]
    raw = detect_all(frame, None, cal_dir=tmp_cal_dir)[0]
    assert (fixed.robot_x, fixed.robot_y) == pytest.approx((115, -600), abs=0.05)
    assert np.hypot(raw.robot_x - 115, raw.robot_y + 600) > 0.2
    assert fixed.size_mm == pytest.approx((10, 5), abs=0.1)


def test_wrong_and_joined_stones_are_told_apart_by_size():
    row = PlacementRow(0, 0, 0, 0, "A", 2.0, length=10, width=5)
    fits = lambda s: jr.size_matches(Stone(0, 0, 0, 1, size_mm=s), row, 0.3)  # noqa: E731
    assert fits((10.8, 5.4)) and fits((9, 4.6)) and fits(None)
    assert not fits((10, 10)) and not fits((6, 6)) and not fits((20, 5))
    assert jr.size_matches(Stone(0, 0, 0, 1, size_mm=(99, 99)), PlacementRow(0, 0, 0, 0, "A"), 0.3)


def test_turn_follows_the_symmetry_of_the_stone():
    assert jr.shortest_delta_c(10, 200, 180) == pytest.approx(-10)
    assert jr.shortest_delta_c(10, 200, 360) == pytest.approx(170)
    assert jr.shortest_delta_c(80, 0, 90) == pytest.approx(-10)
    assert jr.shortest_delta_c(80, 0, 0) == 0


def test_csv_carries_size_and_symmetry_and_old_files_still_load():
    head = "id,target_x,target_y,target_angle,shape_id,thickness,stone_type"
    new = parse_placement_csv(f"{head},length,width,period\n0,1,2,30,A,2,Navet,10.0,5.0,180")[0]
    assert (new.length, new.width, new.period) == (10, 5, 180)
    old = parse_placement_csv(f"{head}\n0,1,2,30,A,2,Navet")[0]
    assert (old.length, old.period) == (0, None)
    with pytest.raises(ValueError):
        parse_placement_csv(f"{head},length,width,period\n0,1,2,30,A,2,Navet,10,5,45")


# ── İş döngüsü ─────────────────────────────────────────────────────────
def _see(monkeypatch, make):
    monkeypatch.setattr(jr, "detect_all", lambda *_a, **k: make(k))


def _stone(x, y, conf=0.9, size=None):
    return Stone(x=0, y=0, angle=0.0, score=conf, area=100, robot_x=x, robot_y=y,
                 orientation="true", orientation_confidence=conf, size_mm=size)


async def test_head_never_goes_down_outside_the_tray(monkeypatch, tmp_cal_dir):
    runner, sim, _ = _runner(monkeypatch, tmp_cal_dir, [(300, -300)])
    # Çerçevenin üstünde, duvara yapışık ve olukta görülen "taşlar" + bir gerçek taş
    _see(monkeypatch, lambda _k: [_stone(142, -650), _stone(126, -650), _stone(20, -715), _stone(60, -640)])
    await runner.prepare()
    await runner.start()
    await asyncio.wait_for(runner._task, 20)
    assert runner.ctx.state.phase == JobPhase.COMPLETE
    after = [*(m[0] for m in sim.moves[1:]), sim.print_time]
    low = [
        m[3] for m, end in zip(sim.moves, after)
        if m[3]["Y"] < -560 and min(sim.tip_at(t) for t in np.linspace(m[0] + m[1], end, 20)) < 20
    ]
    assert low and all((p["X"], p["Y"]) == pytest.approx((60, -640)) for p in low)
    with pytest.raises(ValueError, match="tepsinin dışında"):
        runner.motion.pick_and_carry(142, -650, 2.0, 0.0, (300, -300))


async def test_wrong_size_asks_the_operator_and_type_data_reaches_the_detector(monkeypatch, tmp_cal_dir):
    runner, sim, events = _runner(monkeypatch, tmp_cal_dir, [(300, -300)])
    monkeypatch.setattr(settings, "empty_stone_retries", 2)
    r = runner.rows[0]
    r.length, r.width, r.period = 10.0, 5.0, 360
    asked: list[dict] = []
    _see(monkeypatch, lambda k: (asked.append(k), [_stone(60, -640, size=(6.0, 6.0))])[1])
    await runner.prepare()
    await runner.start()
    await _until(lambda: runner.ctx.state.phase == JobPhase.PAUSED, 25)
    feed = next(e["data"] for e in events if e.get("evt") == "operator_feed_required")
    assert feed == {"reason": "wrong_size", "seen": [6.0, 6.0], "want": [10.0, 5.0]}
    assert asked[0]["is_symmetric"] is False and asked[0]["thickness"] == r.thickness
    assert not any(p == "valf" and v for _, p, v in sim.pins)
    await runner.stop()


async def test_job_stops_when_the_camera_resolution_changed(monkeypatch, tmp_cal_dir):
    runner, _, _ = _runner(monkeypatch, tmp_cal_dir, [(300, -300)])
    cal.save_homography(tmp_cal_dir, np.eye(3), (1080, 1920, 3))
    await runner.prepare()
    await runner.start()
    await asyncio.wait_for(runner._task, 10)
    assert runner.ctx.state.phase == JobPhase.ERROR and "1920×1080" in runner.ctx.state.message

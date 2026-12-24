"""Kumaş hizalama: dış çizgi, referans noktaları, onay butonu ve parça parça yinelenen iş."""

from __future__ import annotations

import asyncio
import math

import pytest
from test_klipper_cycle import _heart, _lit, _released, _runner, _took, _until

from app.config.settings import settings
from app.motion.klipper import KlipperMotion
from app.runtime.state import JobPhase
from app.vision import fabric_align as fa

# 300 × 200 mm ön parça: sol üstü yuvarlak yaka kesimli
PIECE = [(0, 0), (300, 0), (300, 200), (120, 200), *[
    (60 + 60 * math.cos(a), 200 - 60 * math.sin(a)) for a in (0.4, 0.8, 1.2, 1.57, 2.0, 2.4, 2.8)
], (0, 200)]
CIRCLE = [(100 * math.cos(k / 20), 100 * math.sin(k / 20)) for k in range(126)]


def test_contour_is_centred_near_the_tray_and_limits_size(tmp_cal_dir):
    fa.save_contour(tmp_cal_dir, [*PIECE, PIECE[0]])  # kapalı yazılmış çizgi de olur
    assert len(fa.load_contour(tmp_cal_dir)) == len(PIECE)
    pose = fa.load_pose(tmp_cal_dir)
    p = [pose.apply(*q) for q in PIECE]
    assert min(y for _, y in p) == pytest.approx(fa.BED[2] + fa.EDGE)
    assert min(x for x, _ in p) + max(x for x, _ in p) == pytest.approx(fa.BED[0] + fa.BED[1])
    with pytest.raises(fa.FabricAlignError, match="sığar"):
        fa.save_contour(tmp_cal_dir, [(0, 0), (700, 0), (700, 100), (0, 100)])
    with pytest.raises(fa.FabricAlignError, match="kapalı"):
        fa.save_contour(tmp_cal_dir, [(0, 0), (100, 0)])
    assert len(fa.load_contour(tmp_cal_dir)) == len(PIECE)  # reddedilen çizgi eskisini bozmaz
    fa.save_contour(tmp_cal_dir, [])
    assert fa.load_contour(tmp_cal_dir) == [] and fa.load_pose(tmp_cal_dir) == fa.FabricPose()


def test_operator_references_win_over_corners(tmp_cal_dir):
    c = fa.corners(PIECE)
    assert len(c) == 3 and all(min(math.dist(p, q) for q in [(0, 0), (300, 0), (300, 200), (0, 200)]) < 1.5 for p in c)
    fa.save_contour(tmp_cal_dir, PIECE)
    assert fa.load_refs(tmp_cal_dir) == c
    fa.save_contour(tmp_cal_dir, PIECE, [(300, 0), (0, 0)])
    assert fa.load_refs(tmp_cal_dir) == [(300, 0), (0, 0)]  # seçim sırası korunur


def test_bad_references_are_refused(tmp_cal_dir):
    for refs, why in [([(0, 0)], "En az 2"), ([(0, 0), (10, 0)], "uzak"), ([(0, 0), (300, 0), (300, 200), (0, 200)], "En çok 3")]:
        with pytest.raises(fa.FabricAlignError, match=why):
            fa.save_contour(tmp_cal_dir, PIECE, refs)
    with pytest.raises(fa.FabricAlignError, match="keskin köşe yok"):
        fa.save_contour(tmp_cal_dir, CIRCLE)
    fa.save_contour(tmp_cal_dir, CIRCLE, [(-100, 0), (100, 0)])


def test_stones_outside_the_fabric_are_counted():
    assert fa.outside(PIECE, [(150, 100), (299, 1), (310, 100), (60, 190)]) == 2  # dışarıda ve yakada


async def test_api_stores_outline_and_refuses_press_outside_alignment(monkeypatch, tmp_cal_dir):
    from fastapi import HTTPException

    from app.api import fabric
    from app.services import AppServices

    sv = AppServices()
    monkeypatch.setattr(settings, "calibration_dir", tmp_cal_dir)
    monkeypatch.setattr(fabric, "services", sv)
    st = await fabric.set_contour(fabric.ContourBody(points=PIECE, refs=[(0, 0), (300, 0)]))
    assert len(st["refs"]) == 2 and st["guide"] is None
    with pytest.raises(HTTPException):
        await fabric.press(fabric.PressBody(press="next"))
    sv.ctx.state.phase = JobPhase.PAUSED
    with pytest.raises(HTTPException):
        await fabric.set_contour(fabric.ContourBody(points=PIECE))


def test_laser_reaches_every_place_a_fabric_may_lie():
    x1, x2, y1, y2 = fa.BED
    for x in (x1 + fa.EDGE, x2 - fa.EDGE):
        for y in (y1 + fa.EDGE, y2 - fa.EDGE):
            assert KlipperMotion.laser_reaches(x, y), (x, y)


# ── İş döngüsü ─────────────────────────────────────────────────────────
def _setup(monkeypatch, cal, n=2, refs=((0, 0), (400, 0))):
    pts = [(x - 95, y + 400) for x, y in _heart(n)]
    runner, sim, events = _runner(monkeypatch, cal, pts)
    fa.save_contour(cal, [(0, 0), (400, 0), (400, 400), (0, 400)], refs)
    return runner, sim, events, pts


def _dot(sim):
    return sim.pos["X"] + settings.kl_laser_dx, sim.pos["Y"] + settings.kl_laser_dy


def _guides(events):
    return [e["data"] for e in events if e.get("evt") == "fabric_guide"]


async def _press(sim, seconds):
    sim.confirm = True
    await asyncio.sleep(seconds)
    sim.confirm = False
    await asyncio.sleep(0.15)


async def test_button_walks_references_starts_and_comes_back(monkeypatch, tmp_cal_dir):
    runner, sim, events, pts = _setup(monkeypatch, tmp_cal_dir)
    pose = fa.load_pose(tmp_cal_dir)
    want = [pose.apply(0, 0), pose.apply(400, 0)]
    await runner.prepare()
    await runner.start()
    await _until(lambda: len(_guides(events)) == 1)
    assert _dot(sim) == pytest.approx(want[0]) and _lit(sim)
    assert runner.ctx.state.phase == JobPhase.PAUSED
    await _press(sim, 1.3)  # ikinci nokta görülmeden uzun basış başlatmaz
    assert any(e.get("evt") == "fabric_not_ready" for e in events) and len(_guides(events)) == 1
    await _press(sim, 0.2)
    await _until(lambda: len(_guides(events)) == 2)
    assert _dot(sim) == pytest.approx(want[1]) and _lit(sim) and _guides(events)[1]["ready"]
    await _press(sim, 0.2)  # sondan sonra başa döner: 1. nokta yeniden denetlenir
    await _until(lambda: len(_guides(events)) == 3)
    assert _dot(sim) == pytest.approx(want[0]) and _guides(events)[2]["ready"]
    assert not _released(sim)
    await _press(sim, 1.3)
    await _until(lambda: len(_guides(events)) == 4, 30)  # iş bitti, sıradaki kumaş bekleniyor
    assert len(_took(events)) == 2 and runner.pieces == 1 and runner.ctx.state.index == 0
    assert _dot(sim) == pytest.approx(want[0]) and _lit(sim)
    ends = [[m[3] for m in sim.moves if m[0] <= t][-1] for t in _released(sim)]
    assert all(math.dist((e["X"], e["Y"]), pose.apply(*p)) < 0.01 for e, p in zip(ends, pts))
    # Lazer yalnız kafa dururken ve yukarıdayken yanar.
    ev = [(t, v) for t, p, v in sim.pins if p == "lazer"]
    for (t, v), (t2, _) in zip(ev, ev[1:]):
        if v:
            assert sim.tip_at(t) > 24.9 and sim.needle_at(t) > 27.6
            assert not any(m[0] < t2 - 1e-6 and m[0] + m[1] > t + 1e-6 for m in sim.moves)
    await runner.stop()
    assert runner.ctx.state.phase == JobPhase.IDLE


async def test_screen_can_do_the_same_and_held_button_does_nothing(monkeypatch, tmp_cal_dir):
    runner, sim, events, _ = _setup(monkeypatch, tmp_cal_dir, 1)
    sim.confirm = True  # buton önceden basılı kalmış
    await runner.prepare()
    await runner.start()
    await _until(lambda: len(_guides(events)) == 1)
    await asyncio.sleep(1.3)
    assert not any(e.get("evt") == "fabric_not_ready" for e in events) and len(_guides(events)) == 1
    assert runner.guide_press("next")
    await _until(lambda: len(_guides(events)) == 2)
    await runner.resume()  # ekrandaki Devam = uzun basış
    await _until(lambda: runner.pieces == 1, 20)
    await runner.stop()


async def test_estop_while_aligning_stops_the_job(monkeypatch, tmp_cal_dir):
    runner, sim, events, _ = _setup(monkeypatch, tmp_cal_dir, 1)
    await runner.prepare()
    await runner.start()
    await _until(lambda: len(_guides(events)) == 1)
    runner.motion.emergency_stop()
    await asyncio.wait_for(runner._task, 5)
    assert runner.ctx.state.phase == JobPhase.ERROR and sim.shutdown


async def test_unreachable_reference_and_stone_off_fabric_stop_the_job(monkeypatch, tmp_cal_dir):
    runner, sim, _, _ = _setup(monkeypatch, tmp_cal_dir, 1)
    fa.save_contour(tmp_cal_dir, [(0, 0), (580, 0), (580, 400), (0, 400)], [(0, 0), (700, 0)])
    await runner.prepare()
    await runner.start()
    await asyncio.wait_for(runner._task, 10)
    assert runner.ctx.state.phase == JobPhase.ERROR and "2. referans" in runner.ctx.state.message

    runner, sim, _, _ = _setup(monkeypatch, tmp_cal_dir, 1)
    fa.save_contour(tmp_cal_dir, [(0, 0), (50, 0), (50, 50)])
    await runner.prepare()
    await runner.start()
    await asyncio.wait_for(runner._task, 10)
    assert runner.ctx.state.phase == JobPhase.ERROR and "dışında" in runner.ctx.state.message
    assert not any(p == "valf" and v for _, p, v in sim.pins)


async def test_job_without_contour_runs_once(monkeypatch, tmp_cal_dir):
    runner, _, events = _runner(monkeypatch, tmp_cal_dir, _heart(1))
    await runner.prepare()
    await runner.start()
    await asyncio.wait_for(runner._task, 20)
    assert runner.ctx.state.phase == JobPhase.COMPLETE and len(_took(events)) == 1


def test_tray_view_check():
    import numpy as np

    from app.vision.calibration import hidden_mm

    # 1080p, 1/2,7 inç, 3,6 mm mercek, 212,5 mm yukarıda: uzun kenar tepsinin uzununa.
    s = 212.5 / (1920 * 3.6 / 5.37)
    turned = np.array([[0, s, 67 - 540 * s], [s, 0, -650 - 960 * s], [0, 0, 1]])
    assert hidden_mm(turned, (1080, 1920), settings.kl_tray) < 1e-6
    zoomed = np.array([[s / 2, 0, 67 - 480 * s], [0, -s / 2, -650 + 270 * s], [0, 0, 1]])
    assert hidden_mm(zoomed, (1080, 1920), settings.kl_tray) > 20

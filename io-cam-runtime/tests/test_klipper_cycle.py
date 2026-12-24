"""Klipper çevrimi: gerçek zamanlı simülasyonda hız, güvenli yükseklik ve hata yolları."""

from __future__ import annotations

import asyncio
import math
import time

import numpy as np
import pytest

from app.config.settings import settings
from app.glue_sheet.controller import GlueSyringe
from app.motion.gcode_driver import GcodeDriver, MarlinError
from app.motion.klipper import KlipperMotion
from app.motion.klipper_sim import KlipperSim
from app.motion.z_servo import (
    NEEDLE_MIN, NEEDLE_TOP, TIP_MIN, crank_deg, needle_deg, needle_height, tip_height,
)
from app.runtime.csv_loader import PlacementRow
from app.runtime.events import EventBus
from app.runtime.job_runner import JobRunner
from app.runtime.state import JobPhase, RuntimeContext
from app.vision.ai_detect import Stone

T = 2.0  # taş kalınlığı
# (x1, x2, y1, y2, üst z): CAD'deki parçalar. Kafanın altından geçtiği her şey.
OBSTACLES = [
    (-23, 157, -745, -726, 20.0), (-23, 157, -574, -555, 20.0),
    (-23, 7, -726, -574, 20.0), (127, 157, -726, -574, 20.0),
    (8, 42, -782, -718, 35.0),  # hazne oluğu
    (175, 269, -640, -600, 16.0),  # deneme kartı
    (0, 70, -856, -782, 110.0),  # hazne
    (508, 647, -853, -787, 73.0),
]


class _Camera:
    def __init__(self) -> None:
        self.asked: list[float] = []

    def open(self) -> None: ...

    def capture_after(self, t: float, timeout: float = 1.0) -> np.ndarray:
        self.asked.append(t)
        time.sleep(max(0.0, t - time.monotonic()) + 0.035)  # 30 fps kare aralığı
        return np.zeros((8, 8, 3), dtype=np.uint8)


def _heart(n: int) -> list[tuple[float, float]]:
    """Kumaşın ortasında kalp (gerçek işe benzeyen dağılım)."""
    out = []
    for k in range(n):
        a = 2 * math.pi * k / n
        out.append((295 + 9 * 16 * math.sin(a) ** 3,
                    -245 + 9 * (13 * math.cos(a) - 5 * math.cos(2 * a) - 2 * math.cos(3 * a) - math.cos(4 * a))))
    return out


def _runner(monkeypatch, cal_dir, points, *, tiles=62, stones=20):
    import app.runtime.job_runner as jr

    for k, v in {"firmware": "klipper", "settling_ms": 10, "detector": "yolo", "kl_vacuum_sensor": True}.items():
        monkeypatch.setattr(settings, k, v)
    np.save(cal_dir / "homography.npy", np.eye(3))
    rng = np.random.default_rng(1)

    def _detect(*_a, **_k):
        time.sleep(0.08)  # ölçülen en yavaş YOLO karesi
        return [Stone(x=0, y=0, angle=float(rng.uniform(0, 360)), score=0.9, area=100,
                      robot_x=float(rng.uniform(12, 122)), robot_y=float(rng.uniform(-717, -583)),
                      orientation="true", orientation_confidence=0.95) for _ in range(stones)]

    monkeypatch.setattr(jr, "detect_all", _detect)
    events: list = []
    bus = EventBus()

    async def _rec(p):
        events.append(p)

    bus.subscribe(_rec)
    sim = KlipperSim()
    glue = GlueSyringe.from_settings(cal_dir, settings)
    glue.cols = tiles
    runner = JobRunner(
        ctx=RuntimeContext(), bus=bus, motion=KlipperMotion(GcodeDriver.from_serial(sim)), glue=glue,
        camera=_Camera(), template=None, cal_dir=cal_dir,  # type: ignore[arg-type]
        rows=[PlacementRow(i, x, y, 0.0, "T", T) for i, (x, y) in enumerate(points)],
    )
    return runner, sim, events


def _on(sim, pin) -> list[float]:
    """Çıkışın her açılışında açık kaldığı süreler."""
    ev = [(t, v) for t, p, v in sim.pins if p == pin]
    return [b[0] - a[0] for a, b in zip(ev, ev[1:]) if a[1] and not b[1]]


def _lit(sim) -> bool:
    return [v for _, p, v in sim.pins if p == "lazer"][-1] == 1


def _released(sim) -> list[float]:
    """Vakumun kapandığı (taşın bırakıldığı) anlar."""
    ev = [(t, v) for t, p, v in sim.pins if p == "valf"]
    return [b[0] for a, b in zip(ev, ev[1:]) if a[1] and not b[1]]


def _took(events) -> list[float]:
    return [e["data"]["took_ms"] / 1000 for e in events if e.get("evt") == "placed"]


async def _until(cond, timeout=15.0):
    end = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < end, "koşul oluşmadı"
        await asyncio.sleep(0.02)


def test_crank_matches_cad_heights():
    # CAD'de ölçülen: krank açısı → vantuz ucu yüksekliği
    for deg, z in [(0, 25.0), (54.1, 20.29), (77.2, 15.51), (106, 7.99), (124, 3.18)]:
        assert tip_height(deg) == pytest.approx(z, abs=0.01)
        assert crank_deg(tip_height(deg)) == pytest.approx(deg, abs=0.01)
    with pytest.raises(ValueError):
        crank_deg(TIP_MIN - 0.1)
    for deg, z in [(0, 27.65), (124, 15.25)]:
        assert needle_height(deg) == pytest.approx(z, abs=0.02)
        assert needle_deg(needle_height(deg)) == pytest.approx(deg, abs=0.01)
    assert NEEDLE_MIN < settings.kl_purge_z < NEEDLE_TOP


async def test_three_seconds_per_stone_and_nothing_hits(monkeypatch, tmp_cal_dir):
    runner, sim, events = _runner(monkeypatch, tmp_cal_dir, _heart(8))
    await runner.prepare()
    await runner.start()
    await asyncio.wait_for(runner._task, 45)
    assert runner.ctx.state.phase == JobPhase.COMPLETE, runner.ctx.state.message
    took = _took(events)
    assert len(took) == 8 and runner.glue.cursor == 8
    steady = took[1:]  # ilk taş kalkış ve ilk fotoğrafı içerir
    print("çevrim s:", [round(t, 2) for t in steady], "ort", round(sum(steady) / len(steady), 2),
          "duraklama", sim.stalls, round(sim.stall_s, 2))
    assert sum(steady) / len(steady) <= 3.0
    assert _on(sim, "ufle") == pytest.approx([settings.kl_blow_s] * 8, abs=0.002)

    # Hareket boyunca nozul (ve taşıyorsa taş) ile iğne her engelin üstünde mi?
    valve = [(t, v) for t, p, v in sim.pins if p == "valf"]
    worst = 99.0
    for m in sim.moves:
        far = 1 < math.dist((m[2]["X"], m[2]["Y"]), (m[3]["X"], m[3]["Y"]))
        for k in range(41):
            t = m[0] + m[1] * k / 40
            x, y = sim.xy_at(m, t)
            held = [v for tv, v in valve if tv <= t][-1:] == [1]
            low, nz = sim.tip_at(t) - (T if held else 0), sim.needle_at(t)
            ny = y - settings.kl_needle_dy - (nz - settings.kl_fabric_z) * math.tan(math.radians(20))
            for x1, x2, y1, y2, top in OBSTACLES:
                for px, py, z, r in ((x, y, low, 3), (x, ny, nz, 1)):
                    if x1 - r <= px <= x2 + r and y1 - r <= py <= y2 + r and (far or r == 3):
                        worst = min(worst, z - top)
            # Kumaş: uçarken ikisi de yerleşmiş taşların üstünde.
            if y > -519 and far and 0.02 < m[1] and 3 < math.dist((x, y), (m[2]["X"], m[2]["Y"])):
                assert min(low, nz) > settings.kl_fabric_z + T, (t, x, y, low, nz)
    assert worst > 0.3, worst
    # Her damla, iğne yerindeyken ve durarak bırakılır; taş tam damlanın üstüne iner.
    dots = [t for t, p, v in sim.pins if p == "tutkal" and v][settings.kl_purge_dots:]
    drops = _released(sim)
    assert len(dots) == len(drops) == 8
    for td, tp, (px, py) in zip(dots, drops, _heart(8)):
        assert sim.needle_at(td) == pytest.approx(settings.kl_fabric_z + settings.kl_needle_gap, abs=0.02)
        assert not [m for m in sim.moves if m[0] < td + settings.kl_dot_s and td < m[0] + m[1]]
        at = [m[3] for m in sim.moves if m[0] <= td][-1]
        assert (at["X"], at["Y"]) == pytest.approx((px, py + 12), abs=0.2)
        blow = [t for t, p, v in sim.pins if p == "ufle" and v and 0 <= t - tp < 0.01]
        assert len(blow) == 1  # hava darbesi vakum kesilince, kafa kalkmadan
        end = [m[3] for m in sim.moves if m[0] <= tp][-1]
        assert (end["X"], end["Y"]) == pytest.approx((px, py), abs=0.01) and tp - td < 1.0
    assert max(abs(m[3]["A"]) for m in sim.moves) <= 180
    # Her alıştan sonra bir vuruş; kare, taşlar durulduktan sonra alınır. Tepsi dolu: hazne susar.
    taps = [t for t, p, v in sim.pins if p == "vurucu" and v]
    assert len(taps) == 8 and all(0.09 < d < 0.4 for d in _on(sim, "vurucu"))
    for asked, t in zip(runner.camera.asked[1:], taps):
        assert asked - sim.t0 - settings.kl_camera_latency_s - t > settings.kl_tray_settle_s
    assert not _on(sim, "hazne")
    assert not any(m[3]["X"] < settings.kl_chute_x and m[3]["Y"] < settings.kl_chute_y for m in sim.moves)
    # Kamera karesi istendiğinde köprü tepsinin önünden çekilmiş olmalı.
    for asked in runner.camera.asked[1:]:
        ts = asked - settings.kl_camera_latency_s - sim.t0
        m = [m for m in sim.moves if m[0] <= ts][-1]
        assert sim.xy_at(m, min(ts, m[0] + m[1]))[1] >= settings.kl_camera_clear_y - 1


async def test_failed_grip_retries_then_errors_without_touching_glue(monkeypatch, tmp_cal_dir):
    runner, sim, events = _runner(monkeypatch, tmp_cal_dir, _heart(3))
    monkeypatch.setattr(settings, "vacuum_pick_retries", 1)
    sim.grip = False
    await runner.prepare()
    await runner.start()
    await asyncio.wait_for(runner._task, 30)
    assert runner.ctx.state.phase == JobPhase.ERROR
    assert runner.glue.cursor == 0 and not _took(events)
    assert len(_on(sim, "tutkal")) == settings.kl_purge_dots  # yalnız temizleme damlaları


async def test_empty_syringe_pauses_before_pick_and_resumes(monkeypatch, tmp_cal_dir):
    runner, sim, events = _runner(monkeypatch, tmp_cal_dir, _heart(3), tiles=2)
    await runner.prepare()
    await runner.start()

    async def _operator():
        await _until(lambda: runner.ctx.state.phase == JobPhase.PAUSED)
        assert runner.ctx.state.index == 2
        runner.glue.reset()
        await runner.resume()

    await asyncio.wait_for(asyncio.gather(runner._task, _operator()), 40)
    assert runner.ctx.state.phase == JobPhase.COMPLETE and len(_took(events)) == 3


@pytest.mark.parametrize("empty", [True, False])
async def test_tray_without_good_stone_shakes_then_waits_for_operator(monkeypatch, tmp_cal_dir, empty):
    import app.runtime.job_runner as jr

    runner, sim, events = _runner(monkeypatch, tmp_cal_dir, _heart(2))
    monkeypatch.setattr(settings, "empty_stone_retries", 3)
    good, poured = jr.detect_all, []

    def _detect(*a, **k):
        found = good(*a, **k)
        if poured:
            return found
        for s in found:
            s.orientation = "false"
        return [] if empty else found

    monkeypatch.setattr(jr, "detect_all", _detect)
    await runner.prepare()
    await runner.start()
    await _until(lambda: runner.ctx.state.phase == JobPhase.PAUSED)
    assert len(_on(sim, "vurucu")) == 2 * settings.kl_tap_long
    # Boş tepsiye hazne taş akıtır; yeterince taş varsa (hepsi ters) yalnız vurulur.
    assert len(_on(sim, "hazne")) == (2 if empty else 0)
    assert sum(e.get("evt") == "operator_feed_required" for e in events) == 1
    poured.append(1)
    await runner.resume()
    await asyncio.wait_for(runner._task, 20)
    assert runner.ctx.state.phase == JobPhase.COMPLETE and len(_took(events)) == 2


async def test_low_tray_is_topped_up_without_losing_time(monkeypatch, tmp_cal_dir):
    runner, sim, events = _runner(monkeypatch, tmp_cal_dir, _heart(8), stones=5)
    await runner.prepare()
    await runner.start()
    await asyncio.wait_for(runner._task, 45)
    took = _took(events)[1:]
    assert sum(took) / len(took) <= 3.0
    # 5 taş görünüyor: kalan ihtiyaç 2'den çokken akıt, iş sonunda fazla dökme.
    assert len(_on(sim, "hazne")) == 6


async def test_type_change_waits_for_operator_and_uses_new_thickness(monkeypatch, tmp_cal_dir):
    runner, sim, events = _runner(monkeypatch, tmp_cal_dir, _heart(5))
    for r in runner.rows:
        r.stone_type, r.thickness = ("yuvarlak", 2.0) if r.id < 3 else ("damla", 3.0)
    await runner.prepare()
    await runner.start()
    await _until(lambda: runner.ctx.state.phase == JobPhase.PAUSED)
    assert runner.ctx.state.index == 3
    asks = [e["data"] for e in events if e.get("evt") == "stone_load_required"]
    assert [(a["stone_type"], a["count"], a["change"]) for a in asks] == [
        ("yuvarlak", 3, False), ("damla", 2, True)]
    n = len(sim.servo)
    await runner.resume()
    await asyncio.wait_for(runner._task, 25)
    assert runner.ctx.state.phase == JobPhase.COMPLETE and len(_took(events)) == 5
    # 3 mm taş 1 mm yukarıdan bırakılır.
    low = [min(tip_height(d) for _, d in part) for part in (sim.servo[:n], sim.servo[n:])]
    assert low[1] - low[0] == pytest.approx(1.0, abs=0.05)


async def test_estop_stops_queue_and_needs_home(monkeypatch, tmp_cal_dir):
    runner, sim, events = _runner(monkeypatch, tmp_cal_dir, _heart(4))
    await runner.prepare()
    await runner.start()
    await _until(lambda: _took(events))
    runner.ctx.stop_requested = True
    runner.motion.emergency_stop()
    await asyncio.wait_for(runner._task, 5)
    assert runner.ctx.state.phase == JobPhase.ERROR
    assert sim.written[-1] == "M112" and runner.ctx.state.index == 1
    await asyncio.to_thread(runner.motion.home)
    assert "FIRMWARE_RESTART" in sim.written and not sim.shutdown


async def test_stop_and_pause_leave_no_stone_in_hand(monkeypatch, tmp_cal_dir):
    runner, sim, events = _runner(monkeypatch, tmp_cal_dir, _heart(6))
    await runner.prepare()
    await runner.start()
    await _until(lambda: _took(events))
    await runner.pause()
    await asyncio.sleep(3.5)
    n = runner.ctx.state.index
    await asyncio.sleep(0.5)
    assert runner.ctx.state.index == n <= 3
    await runner.stop()
    assert runner.ctx.state.phase == JobPhase.IDLE
    assert [v for _, p, v in sim.pins if p == "valf"][-1] == 0


def test_error_reply_does_not_shift_later_answers():
    mc = KlipperMotion(GcodeDriver.from_serial(KlipperSim()))
    with pytest.raises(MarlinError, match="Unknown"):
        mc.driver.send("BOYLE_KOMUT_YOK")
    assert mc.print_clock() > 0


def test_unreachable_or_too_thick_job_is_refused():
    mc = KlipperMotion(GcodeDriver.from_serial(KlipperSim()))
    mc.check_reach([(300, -245)], T)
    with pytest.raises(ValueError, match="erişim"):
        mc.check_reach([(700, -245)], T)
    with pytest.raises(ValueError, match="geçemez"):
        mc.check_reach([(300, -245)], 4.5)
    with pytest.raises(ValueError, match="erişim"):
        mc.check_reach([(300, 75)], T)  # nozul yetişir, iğne yetişmez


async def test_needle_is_purged_again_after_a_long_wait(monkeypatch, tmp_cal_dir):
    runner, sim, events = _runner(monkeypatch, tmp_cal_dir, _heart(2))
    monkeypatch.setattr(settings, "kl_purge_idle_s", 2.0)
    for r in runner.rows:
        r.stone_type = f"tip{r.id}"  # ikinci taştan önce operatör beklenir
    await runner.prepare()
    await runner.start()
    await _until(lambda: runner.ctx.state.phase == JobPhase.PAUSED)
    await asyncio.sleep(2.2)
    await runner.resume()
    await asyncio.wait_for(runner._task, 20)
    n = settings.kl_purge_dots
    at = [[m[3] for m in sim.moves if m[0] <= t][-1]["Y"] < -590 for t, p, v in sim.pins if p == "tutkal" and v]
    assert at == [True] * n + [False] + [True] * n + [False]
    ends = [[m[3] for m in sim.moves if m[0] <= t][-1] for t, p, v in sim.pins if p == "tutkal" and v]
    spots = {(round(e["X"], 1), round(e["Y"], 1)) for e in ends if e["Y"] < -590}
    assert len(spots) == 2 * n  # damlalar üst üste gelmez


def test_dispenser_settings_survive_restart(monkeypatch, tmp_cal_dir):
    from app.motion.dispenser import load_dispenser, save_dispenser

    for k in ("kl_dot_s", "kl_needle_dy", "kl_syringe_dots"):
        monkeypatch.setattr(settings, k, getattr(settings, k))
    save_dispenser(tmp_cal_dir, {"kl_dot_s": 0.2, "kl_needle_dy": 11.4, "kl_syringe_dots": 320})
    settings.kl_dot_s = settings.kl_needle_dy = 9.0
    load_dispenser(tmp_cal_dir)
    assert (settings.kl_dot_s, settings.kl_needle_dy, settings.kl_syringe_dots) == (0.2, 11.4, 320)


async def test_dispenser_api_tests_dots_and_refuses_during_job(monkeypatch, tmp_cal_dir):
    from fastapi import HTTPException

    from app.api import dispenser as api
    from app.services import AppServices

    sv = AppServices()
    for k, v in {"firmware": "klipper", "mock_hardware": True, "calibration_dir": tmp_cal_dir}.items():
        monkeypatch.setattr(settings, k, v)
    monkeypatch.setattr(api, "services", sv)
    monkeypatch.setattr(api, "_last", None)
    with pytest.raises(HTTPException):
        await api.show_last(api.ShowBody())
    st = await api.test_dots(api.TestBody(dots=2, seconds=0.3))
    sim = sv.motion.driver.ser
    assert _on(sim, "tutkal") == pytest.approx([0.3, 0.3], abs=0.02)
    await api.show_last(api.ShowBody())
    assert (sim.pos["X"], sim.pos["Y"]) == pytest.approx(st["last_dot"])
    await api.show_last(api.ShowBody(tool="laser"))
    assert (sim.pos["X"] - 10, sim.pos["Y"] - 13) == pytest.approx(st["last_dot"]) and _lit(sim)
    sv.ctx.state.phase = JobPhase.RUNNING
    with pytest.raises(HTTPException):
        await api.test_dots(api.TestBody())

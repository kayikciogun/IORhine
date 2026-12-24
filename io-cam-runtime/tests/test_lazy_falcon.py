from __future__ import annotations

import app.vision.vlm_worker as w


class _FakeThread:
    started: list = []

    def __init__(self, target=None, daemon=None):
        self.target = target

    def start(self):
        _FakeThread.started.append(self.target)


def _reset(monkeypatch, *, yolo: bool):
    _FakeThread.started = []
    monkeypatch.setattr(w.threading, "Thread", _FakeThread)
    monkeypatch.setattr(w, "_worker_started", False)
    monkeypatch.setattr(w, "_ai_status", "uninitialized")
    monkeypatch.setattr(w, "_yolo_mode", lambda: yolo)


def test_falcon_load_marks_loading_before_thread_runs(monkeypatch):
    _reset(monkeypatch, yolo=False)
    w.get_ai_model()
    # Çağıran aynı istekte "loading" görür (uninitialized sanıp yeniden denemez).
    assert w.ai_status() == "loading"
    assert _FakeThread.started == [w._ai_worker_thread]


def test_get_ai_model_is_idempotent(monkeypatch):
    _reset(monkeypatch, yolo=False)
    w.get_ai_model()
    w.get_ai_model()
    assert len(_FakeThread.started) == 1


def test_yolo_mode_never_starts_falcon(monkeypatch):
    _reset(monkeypatch, yolo=True)
    w.get_ai_model()
    assert _FakeThread.started == [w._yolo_worker_thread]
    assert w._ai_worker_thread not in _FakeThread.started

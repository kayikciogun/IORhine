from __future__ import annotations

import cv2
import numpy as np

from app.vision import stone_data as sd
from app.vision import yolo_detect


def test_yolo_line_normalizes_and_rejects_tiny():
    assert sd.yolo_line("true", (10, 20, 50, 60), 100, 200) == "1 0.300000 0.200000 0.400000 0.200000"
    assert sd.yolo_line("false", (0, 0, 40, 40), 400, 400).startswith("0 ")
    assert sd.yolo_line("true", (10, 10, 11, 11), 100, 100) is None


def test_detect_prefers_face_up_and_respects_max(monkeypatch):
    frame = np.full((200, 300, 3), 235, dtype=np.uint8)
    cv2.circle(frame, (60, 60), 20, (30, 30, 30), -1)
    cv2.circle(frame, (200, 120), 20, (30, 30, 30), -1)
    fake = [
        ((40.0, 40.0, 80.0, 80.0), 0.95, "false"),
        ((180.0, 100.0, 220.0, 140.0), 0.70, "true"),
    ]
    monkeypatch.setattr(yolo_detect, "_predict", lambda f, imgsz, conf: fake)

    objs, _vis, text = yolo_detect.detect(frame, max_stones=1, draw=False)
    assert text == "yolo"
    assert len(objs) == 1
    assert objs[0]["orientation"] == "true"  # düz önce, güveni düşük olsa bile
    assert (objs[0]["cx"], objs[0]["cy"]) == (200, 120)

    objs2, vis, _ = yolo_detect.detect(frame, max_stones=5, draw=True)
    assert [o["orientation"] for o in objs2] == ["true", "false"]
    assert vis.shape == frame.shape and not np.array_equal(vis, frame)
    for o in objs2:
        assert {"cx", "cy", "angle", "orientation_confidence", "bx1", "contour"} <= o.keys()


def test_detect_empty(monkeypatch):
    monkeypatch.setattr(yolo_detect, "_predict", lambda f, imgsz, conf: [])
    objs, _vis, _ = yolo_detect.detect(np.full((50, 50, 3), 200, dtype=np.uint8), draw=False)
    assert objs == []


def test_dedupe_same_stone_keeps_higher_conf_across_classes():
    # Aynı taş: duz 0.90 + ters 0.31 → sadece duz kalsın
    dets = [
        ((100.0, 100.0, 160.0, 160.0), 0.90, "true"),
        ((105.0, 102.0, 158.0, 158.0), 0.31, "false"),
        ((300.0, 80.0, 360.0, 140.0), 0.70, "false"),  # ayrı taş
    ]
    out = yolo_detect._dedupe_same_stone(dets)
    assert len(out) == 2
    assert out[0][2] == "true" and out[0][1] == 0.90
    assert out[1][2] == "false" and abs(out[1][0][0] - 300.0) < 1

"""«Yeni taş»: fotoğraf deposu, sınav ayrımı, puanlama, modeli değiştirme ve geri alma."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from fastapi import HTTPException

from app.api import stones as api
from app.services import services
from app.vision import stone_data as sd
from app.vision import stone_train as st
from app.vision import yolo_detect


@pytest.fixture(autouse=True)
def dirs(tmp_path, monkeypatch):
    monkeypatch.setattr(sd, "ROOT", tmp_path / "stones")
    monkeypatch.setattr(st, "MODEL_DIR", tmp_path / "model")
    monkeypatch.setattr(st, "_proc", None)
    monkeypatch.setattr(api, "_photo", None)
    (tmp_path / "model" / "new").mkdir(parents=True)
    return tmp_path


def _box(x, y, size=30, **kw):
    return {"bx1": x, "by1": y, "bx2": x + size, "by2": y + size, **kw}


FRAME = np.full((100, 200, 3), 230, dtype=np.uint8)


def test_names_ids_and_path_safety(dirs):
    s = sd.create_stone("Şeker Işıltı 5 mm")
    assert s["id"] == "seker_isilti_5_mm" and s["name"] == "Şeker Işıltı 5 mm"
    with pytest.raises(ValueError):
        sd.create_stone("Şeker Işıltı 5 mm")
    for bad in ("../x", "", "a/b", ".."):
        with pytest.raises(ValueError):
            sd.delete_stone(bad)
    with pytest.raises(ValueError):
        sd.save_photo("yok", FRAME, [_box(1, 1, label="true")])
    sd.delete_stone(s["id"])
    assert sd.list_stones() == []


def test_photo_saved_with_labels_and_unmarked_painted():
    sid = sd.create_stone("A")["id"]
    frame = FRAME.copy()
    frame[10:40, 10:40] = 0
    frame[60:90, 150:180] = 0
    info = sd.save_photo(sid, frame, [_box(10, 10, label="true")], [_box(150, 60)])
    assert (info["up"], info["down"], info["photos"], info["ready"]) == (1, 0, 1, False)
    saved = cv2.imread(str(sd.photos(sid)[0]))
    assert saved[75, 165, 0] > 200 and saved[25, 25, 0] < 40
    with pytest.raises(ValueError):
        sd.save_photo(sid, frame, [_box(1, 1, 1, label="true")])


def test_exam_photos_stay_in_the_exam_as_more_are_added():
    sid = sd.create_stone("A")["id"]
    for _ in range(7):
        sd.save_photo(sid, FRAME, [_box(10, 10, label="true")])
    _, exam = sd.split_photos()
    for _ in range(5):
        sd.save_photo(sid, FRAME, [_box(10, 10, label="false")])
    train2, exam2 = sd.split_photos()
    assert len(exam) == 1 and exam[0] in exam2 and len(exam2) == 2
    assert not set(train2) & set(exam2)


def test_score_counts_found_and_wrong():
    sid = sd.create_stone("A")["id"]
    sd.save_photo(sid, FRAME, [_box(10, 10, label="true"), _box(60, 10, label="true"), _box(110, 10, label="false")])

    def predict(_img):
        return [
            ((10, 10, 40, 40), 0.9, "true"),
            ((60, 10, 90, 40), 0.3, "true"),  # güveni düşük: makine almaz
            ((110, 10, 140, 40), 0.8, "true"),  # ters taşı düz sandı
        ]

    r = st.score(predict, sd.photos(sid), 0.5)
    assert (r["up"], r["found"], r["wrong"]) == (2, 50, 50)


def test_train_needs_enough_examples():
    sid = sd.create_stone("A")["id"]
    with pytest.raises(ValueError, match="En az 100 düz"):
        st.start(sid)


def test_dead_training_is_reported_not_stuck():
    st._write({"phase": "running", "pid": 999999, "pid_time": 1.0})
    assert st.state()["phase"] == "error" and not st.running()


@pytest.fixture
def model_files(monkeypatch):
    best = st.MODEL_DIR / "best.pt"
    best.write_text("eski")
    (st.MODEL_DIR / "new" / "best.pt").write_text("yeni")
    st._write({"phase": "done", "result": {}})
    monkeypatch.setattr(yolo_detect, "weights_path", lambda: best)
    monkeypatch.setattr(yolo_detect, "preload", lambda: True)
    monkeypatch.setattr(yolo_detect, "check", lambda p: None)
    return best


def test_use_and_undo_swap_models(model_files):
    assert st.use_new()["in_use"] and model_files.read_text() == "yeni"
    with pytest.raises(ValueError):
        st.use_new()
    assert not st.undo()["in_use"] and model_files.read_text() == "eski"
    assert st.undo()["in_use"] and model_files.read_text() == "yeni"


def test_broken_new_model_never_touches_the_working_one(model_files, monkeypatch):
    def broken(_p):
        raise RuntimeError("bozuk")

    monkeypatch.setattr(yolo_detect, "check", broken)
    with pytest.raises(RuntimeError):
        st.use_new()
    assert model_files.read_text() == "eski" and not (st.MODEL_DIR / "previous.pt").exists()


def test_model_cannot_change_while_machine_works(model_files, monkeypatch):
    monkeypatch.setattr(services, "runner", SimpleNamespace(_task=SimpleNamespace(done=lambda: False)))
    for call in (api.model_use(), api.model_undo(), api.train("a")):
        with pytest.raises(HTTPException) as e:
            asyncio.run(call)
        assert e.value.status_code == 409
    assert model_files.read_text() == "eski"


def test_photo_works_without_a_model_and_saves_once(monkeypatch):
    def none(*_a):
        raise FileNotFoundError("model yok")

    monkeypatch.setattr(yolo_detect, "_predict", none)
    monkeypatch.setattr(services, "camera", SimpleNamespace(open=lambda: None, capture_ready=lambda: FRAME, close=lambda: None))
    sid = sd.create_stone("A")["id"]

    async def go():
        p = await api.take_photo()
        assert p["boxes"] == [] and (p["width"], p["height"]) == (200, 100)
        body = api.SaveBody(photo_id=p["photo_id"], labels=[_box(10, 10, label="false")])
        assert (await api.save_photo(sid, body))["down"] == 1
        with pytest.raises(HTTPException):
            await api.save_photo(sid, body)

    asyncio.run(go())

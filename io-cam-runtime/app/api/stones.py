"""«Yeni taş» ekranı: fotoğraf çek, işaretle, öğret, kullan."""
from __future__ import annotations

import asyncio
import base64
import uuid
from typing import Any, Callable, Literal

import cv2
import numpy as np
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.vision import stone_data, stone_train

router = APIRouter(prefix="/api/stones", tags=["stones"])

# İşaretlenmeyi bekleyen son fotoğraf; kaydederken kamera karesinin aslı kullanılır.
_photo: tuple[str, np.ndarray] | None = None


async def _run(fn: Callable[..., Any], *args: Any) -> Any:
    try:
        return await asyncio.to_thread(fn, *args)
    except (ValueError, RuntimeError, OSError) as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


def _refuse_while_working() -> None:
    from app.services import services

    task = getattr(services.runner, "_task", None)
    if task is not None and not task.done():
        raise HTTPException(status_code=409, detail="Makine çalışıyor. Önce işi bitirin ya da durdurun.")


class StoneBody(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)


class Box(BaseModel):
    bx1: int
    by1: int
    bx2: int
    by2: int


class LabeledBox(Box):
    label: Literal["true", "false"]


class SaveBody(BaseModel):
    photo_id: str
    labels: list[LabeledBox] = Field(..., min_length=1, max_length=300)
    ignore: list[Box] = Field(default_factory=list, max_length=300)


@router.get("")
async def list_stones() -> dict[str, Any]:
    return {"stones": await _run(stone_data.list_stones)}


@router.post("")
async def create_stone(body: StoneBody) -> dict[str, Any]:
    return await _run(stone_data.create_stone, body.name)


@router.post("/photo")
async def take_photo() -> dict[str, Any]:
    """Fotoğraf + şimdiki modelin bulduğu kutular. Model yoksa kutular elle çizilir."""
    global _photo
    from app.services import services

    def work() -> tuple[np.ndarray, list[dict[str, Any]]]:
        from app.config.settings import load_settings
        from app.vision import yolo_detect

        camera = services.ensure_camera()
        camera.open()  # açıksa bir şey yapmaz
        frame = camera.capture_ready()
        if frame is None or frame.size == 0:
            raise RuntimeError("Kameradan görüntü alınamadı.")
        frame = frame.copy()
        cfg = load_settings()
        try:
            dets = yolo_detect._predict(frame, cfg.yolo_imgsz, cfg.yolo_conf)
        except Exception as e:  # model yok ya da yüklenmiyor: elle çizim yine çalışsın
            print(f"[STONES] kutu önerisi yok: {e}", flush=True)
            dets = []
        boxes = [dict(zip(("bx1", "by1", "bx2", "by2"), (round(v) for v in box))) for box, _, _ in dets]
        return frame, boxes

    frame, boxes = await _run(work)
    ok, buf = await asyncio.to_thread(cv2.imencode, ".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 88])
    if not ok:
        raise HTTPException(status_code=500, detail="Fotoğraf hazırlanamadı.")
    _photo = (uuid.uuid4().hex, frame)
    return {
        "photo_id": _photo[0],
        "image": "data:image/jpeg;base64," + base64.b64encode(buf).decode("ascii"),
        "width": frame.shape[1],
        "height": frame.shape[0],
        "boxes": boxes,
    }


@router.get("/model")
async def model_state() -> dict[str, Any]:
    return await _run(stone_train.state)


@router.post("/model/cancel")
async def model_cancel() -> dict[str, Any]:
    return await _run(stone_train.cancel)


@router.post("/model/use")
async def model_use() -> dict[str, Any]:
    _refuse_while_working()
    return await _run(stone_train.use_new)


@router.post("/model/undo")
async def model_undo() -> dict[str, Any]:
    _refuse_while_working()
    return await _run(stone_train.undo)


@router.post("/{stone_id}/photos")
async def save_photo(stone_id: str, body: SaveBody) -> dict[str, Any]:
    global _photo
    if _photo is None or _photo[0] != body.photo_id:
        raise HTTPException(status_code=409, detail="Bu fotoğraf artık yok. Yeniden çekin.")
    info = await _run(
        stone_data.save_photo, stone_id, _photo[1],
        [b.model_dump() for b in body.labels], [b.model_dump() for b in body.ignore],
    )
    _photo = None  # aynı fotoğraf iki kez kaydedilmesin
    return info


@router.post("/{stone_id}/train")
async def train(stone_id: str) -> dict[str, Any]:
    _refuse_while_working()
    return await _run(stone_train.start, stone_id)


@router.delete("/{stone_id}")
async def delete_stone(stone_id: str) -> dict[str, Any]:
    if await _run(stone_train.running):
        raise HTTPException(status_code=409, detail="Eğitim sürerken taş silinemez.")
    await _run(stone_data.delete_stone, stone_id)
    return {"ok": True}

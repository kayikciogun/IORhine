"""Kumaş: dış çizgi ve referans noktaları; hizalama sırasında ekrandan onay."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.config.settings import settings
from app.runtime.state import JobPhase
from app.services import services
from app.vision import fabric_align as fa

router = APIRouter(prefix="/api/fabric", tags=["fabric"])


class ContourBody(BaseModel):
    points: list[tuple[float, float]] = Field(max_length=5000)
    refs: list[tuple[float, float]] = Field(default=[], max_length=3)


class PressBody(BaseModel):
    press: Literal["next", "start"]


def _status() -> dict:
    cal = settings.calibration_dir
    pose = fa.load_pose(cal)
    runner = services.runner
    return {
        "bed": fa.BED,
        "contour": [pose.apply(*p) for p in fa.load_contour(cal)],
        "refs": [pose.apply(*p) for p in fa.load_refs(cal)],
        "targets": [pose.apply(r.target_x, r.target_y) for r in services.rows],
        "guide": runner.guide if runner else None,
        "pieces": runner.pieces if runner else 0,
        "button": settings.kl_confirm_button,
    }


@router.get("")
async def fabric_status():
    return _status()


@router.put("/contour")
async def set_contour(body: ContourBody):
    if services.ctx.state.phase in (JobPhase.RUNNING, JobPhase.STOPPING, JobPhase.PAUSED):
        raise HTTPException(status_code=409, detail="İş sürerken kumaş değiştirilemez; önce işi durdurun")
    try:
        fa.save_contour(settings.calibration_dir, body.points, body.refs)
    except fa.FabricAlignError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return _status()


@router.post("/press")
async def press(body: PressBody):
    """Makinedeki onay butonunun ekrandaki karşılığı."""
    if services.runner is None or not services.runner.guide_press(body.press):
        raise HTTPException(status_code=409, detail="Şu an hizalama beklenmiyor")
    return _status()

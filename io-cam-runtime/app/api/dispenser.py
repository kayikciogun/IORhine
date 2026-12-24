"""Yapıştırıcı şırıngası: damla denemesi ve iğne payı ayarı."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.api.manual_motion import require_idle, run_motion
from app.config.settings import settings
from app.motion.dispenser import dispenser_config, save_dispenser
from app.services import services

router = APIRouter(prefix="/api/dispenser", tags=["dispenser"])
_last: tuple[float, float] | None = None


class ConfigBody(BaseModel):
    kl_dot_s: float | None = Field(default=None, ge=0.02, le=2)
    kl_needle_dx: float | None = Field(default=None, ge=-5, le=5)
    kl_needle_dy: float | None = Field(default=None, ge=7, le=17)
    kl_needle_gap: float | None = Field(default=None, ge=0.1, le=2)
    kl_syringe_dots: int | None = Field(default=None, ge=1)
    kl_laser_dx: float | None = Field(default=None, ge=-16, le=-4)
    kl_laser_dy: float | None = Field(default=None, ge=-19, le=-7)


class TestBody(BaseModel):
    dots: int = Field(default=5, ge=1, le=20)
    seconds: float | None = Field(default=None, ge=0.02, le=2)


def _status() -> dict:
    return {
        "enabled": settings.firmware == "klipper",
        "config": dispenser_config(),
        "last_dot": _last,
        "glue": services.ensure_glue().status(),
    }


@router.get("")
async def status():
    return _status()


@router.put("")
async def configure(body: ConfigBody):
    require_idle(services)
    save_dispenser(settings.calibration_dir, body.model_dump())
    services.reload_glue_sheet()
    return _status()


@router.post("/test")
async def test_dots(body: TestBody):
    """Deneme kartına damla bırak."""
    global _last
    _last = await run_motion(services, lambda m: m.purge(body.dots, body.seconds))
    return _status()


class ShowBody(BaseModel):
    tool: Literal["nozzle", "laser"] = "nozzle"


@router.post("/show")
async def show_last(body: ShowBody):
    """Vantuzu ya da lazeri son damlanın üstüne getir: aradaki kayma paya eklenir."""
    if _last is None:
        raise HTTPException(status_code=409, detail="Önce damla deneyin")
    x, y = _last
    if body.tool == "laser":
        await run_motion(services, lambda m: m.point_at(x, y))
    else:
        await run_motion(services, lambda m: (m.laser(False), m.hover_over(x, y, settings.kl_purge_z)))
    return _status()

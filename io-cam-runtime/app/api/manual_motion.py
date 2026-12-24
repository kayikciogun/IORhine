"""İş dışındaki kafa hareketleri: yalnız iş yokken, tek seferde bir hareket."""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import TypeVar

from fastapi import HTTPException

from app.config.settings import settings
from app.motion.gcode_driver import MarlinError
from app.motion.klipper import KlipperMotion
from app.runtime.state import JobPhase
from app.services import AppServices

T = TypeVar("T")
_busy = asyncio.Lock()


def require_idle(services: AppServices) -> None:
    if settings.firmware != "klipper":
        raise HTTPException(status_code=409, detail="Bu özellik yalnız Klipper modunda çalışır")
    phase = services.ctx.state.phase
    if phase in (JobPhase.RUNNING, JobPhase.STOPPING, JobPhase.PAUSED):
        raise HTTPException(status_code=409, detail="İş sürerken kafa elle hareket ettirilemez; önce işi durdurun")


async def run_motion(services: AppServices, fn: Callable[[KlipperMotion], T]) -> T:
    require_idle(services)
    if _busy.locked():
        raise HTTPException(status_code=409, detail="Önceki hareket sürüyor")
    async with _busy:
        try:
            await services.init_hardware_async()
            motion = services.motion
            assert isinstance(motion, KlipperMotion)

            def _run() -> T:
                if not motion.homed:
                    motion.home()
                return fn(motion)

            return await asyncio.to_thread(_run)
        except (MarlinError, OSError, ValueError) as e:
            raise HTTPException(status_code=503, detail=str(e)) from e

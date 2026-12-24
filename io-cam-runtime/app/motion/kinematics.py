from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass
class FabricOffset:
    dx: float = 0.0
    dy: float = 0.0
    theta_deg: float = 0.0


def fabric_to_robot(
    target_x: float,
    target_y: float,
    offset: FabricOffset,
) -> tuple[float, float]:
    a = math.radians(offset.theta_deg)
    c, s = math.cos(a), math.sin(a)
    return (
        c * target_x - s * target_y + offset.dx,
        s * target_x + c * target_y + offset.dy,
    )

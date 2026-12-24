"""Nozul ve yapıştırıcı iğnesi: ikisi de MG90S servo + krank + biyel. Yükseklik ↔ krank açısı.

Yükseklikler ucun tabla üstünden mm'sidir. Nozul (r=15, L=50): 0° → 25,0 mm, 124° → 3,18 mm.
İğne (r=9,2, L=26, düşeyden 20° yatık): 0° → 27,65 mm, 124° → 15,25 mm.
Formüller CAD modelinde ölçülen yükseklikle aynıdır.
"""
from __future__ import annotations

import math

CRANK_R = 15.0
ROD_L = 50.0
TIP_TOP = 25.0
MAX_DEG = 124.0


def tip_height(deg: float) -> float:
    a = math.radians(deg)
    return TIP_TOP - (
        CRANK_R * (1 - math.cos(a)) - ROD_L + math.sqrt(ROD_L**2 - (CRANK_R * math.sin(a)) ** 2)
    )


TIP_MIN = tip_height(MAX_DEG)


def crank_deg(tip_z: float) -> float:
    """Nozul ucunu ``tip_z`` yüksekliğine getiren krank açısı."""
    if not TIP_MIN - 1e-6 <= tip_z <= TIP_TOP + 1e-6:
        raise ValueError(
            f"Nozul {tip_z:.2f} mm yüksekliğe gidemez; servo aralığı {TIP_MIN:.2f}…{TIP_TOP:.2f} mm"
        )
    lo, hi = 0.0, MAX_DEG
    for _ in range(40):
        mid = (lo + hi) / 2
        if tip_height(mid) > tip_z:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


NEEDLE_R = 9.2
NEEDLE_ROD = 26.0
NEEDLE_TILT = math.radians(20)
NEEDLE_TOP = 27.65


def needle_height(deg: float) -> float:
    a = math.radians(deg)
    drop = (
        NEEDLE_R * (1 - math.cos(a)) - NEEDLE_ROD
        + math.sqrt(NEEDLE_ROD**2 - (NEEDLE_R * math.sin(a)) ** 2)
    )
    return NEEDLE_TOP - drop * math.cos(NEEDLE_TILT)


NEEDLE_MIN = needle_height(MAX_DEG)


def needle_deg(tip_z: float) -> float:
    """İğne ucunu ``tip_z`` yüksekliğine getiren krank açısı."""
    if not NEEDLE_MIN - 1e-6 <= tip_z <= NEEDLE_TOP + 1e-6:
        raise ValueError(
            f"İğne {tip_z:.2f} mm yüksekliğe gidemez; aralık {NEEDLE_MIN:.2f}…{NEEDLE_TOP:.2f} mm"
        )
    lo, hi = 0.0, MAX_DEG
    for _ in range(40):
        mid = (lo + hi) / 2
        if needle_height(mid) > tip_z:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2

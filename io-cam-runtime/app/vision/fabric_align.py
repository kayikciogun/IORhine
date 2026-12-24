"""Kumaşın yeri: lazer nokta sırayla referans noktalarını gösterir, operatör kumaşı onlara koyar.

Kumaşın levhadaki yeri baştan bellidir (``default_pose``); makine kumaşı aramaz.
"""
from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path

import cv2
import numpy as np

BED = (-5.0, 595.0, -531.0, 69.0)  # dizgi levhası: x1, x2, y1, y2
EDGE = 5.0  # kumaş levhanın kenarına en çok bu kadar yaklaşır
MIN_REF_GAP = 40.0  # yakın iki nokta kumaşın açısını tutmaz


class FabricAlignError(Exception):
    pass


@dataclass
class FabricPose:
    dx: float = 0.0
    dy: float = 0.0
    theta_deg: float = 0.0

    def apply(self, x: float, y: float) -> tuple[float, float]:
        a = math.radians(self.theta_deg)
        c, s = math.cos(a), math.sin(a)
        return c * x - s * y + self.dx, s * x + c * y + self.dy


# ── Kumaşın dış çizgisi ────────────────────────────────────────────────
def _contour_path(cal_dir: Path) -> Path:
    return cal_dir / "fabric_contour.json"


def _load(cal_dir: Path) -> dict:
    p = _contour_path(cal_dir)
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}


def load_contour(cal_dir: Path) -> list[tuple[float, float]]:
    return [(float(x), float(y)) for x, y in _load(cal_dir).get("points", [])]


def load_refs(cal_dir: Path) -> list[tuple[float, float]]:
    """Operatörün seçtiği referans noktaları; seçmediyse kumaşın köşeleri."""
    d = _load(cal_dir)
    return [(float(x), float(y)) for x, y in d.get("refs") or corners(d.get("points", []))]


def save_contour(cal_dir: Path, points, refs=()) -> None:
    """Kumaşın çizgisini ve referanslarını kaydet, levhadaki yerini belirle. Boş liste siler."""
    pts = np.asarray(points, float).reshape(-1, 2)
    if len(pts) and np.linalg.norm(pts[0] - pts[-1]) < 0.01:
        pts = pts[:-1]
    if not len(pts):
        _contour_path(cal_dir).unlink(missing_ok=True)
        return save_pose(cal_dir, FabricPose())
    if len(pts) < 3 or abs(cv2.contourArea(pts.astype(np.float32))) < 100:
        raise FabricAlignError("Kumaş dış çizgisi kapalı bir alan oluşturmuyor")
    rows = [(round(float(x), 3), round(float(y), 3)) for x, y in pts]
    picked = [(round(float(x), 3), round(float(y), 3)) for x, y in refs]
    used = picked or corners(rows)
    if len(used) < 2:
        raise FabricAlignError(
            "En az 2 referans noktası gerekli" if picked
            else "Kumaşta keskin köşe yok; tasarım ekranında 2-3 referans noktası seçin"
        )
    if len(used) > 3:
        raise FabricAlignError("En çok 3 referans noktası seçilebilir")
    if min(math.dist(a, b) for k, a in enumerate(used) for b in used[:k]) < MIN_REF_GAP:
        raise FabricAlignError(f"Referans noktaları birbirinden en az {MIN_REF_GAP:g} mm uzak olmalı")
    pose = default_pose(rows)
    cal_dir.mkdir(parents=True, exist_ok=True)
    _contour_path(cal_dir).write_text(json.dumps({"points": rows, "refs": picked}), encoding="utf-8")
    save_pose(cal_dir, pose)


def default_pose(contour) -> FabricPose:
    """Kumaşı levhada ortala, öne yanaştır: tepsiye yakın olunca yol kısalır."""
    p = np.asarray(contour, float)
    (x1, y1), (x2, y2) = p.min(0), p.max(0)
    w, h = x2 - x1, y2 - y1
    if w > BED[1] - BED[0] - 2 * EDGE or h > BED[3] - BED[2] - 2 * EDGE:
        raise FabricAlignError(
            f"Kumaş {w:.0f} × {h:.0f} mm; levhaya en çok "
            f"{BED[1] - BED[0] - 2 * EDGE:.0f} × {BED[3] - BED[2] - 2 * EDGE:.0f} mm sığar"
        )
    return FabricPose((BED[0] + BED[1]) / 2 - (x1 + x2) / 2, BED[2] + EDGE - y1)


def corners(contour) -> list[tuple[float, float]]:
    """Hizalamaya uygun üç köşe: keskin ve birbirinden uzak. Yuvarlak kumaşta boş döner."""
    p = np.asarray(contour, np.float32).reshape(-1, 1, 2)
    if len(p) < 3:
        return []
    q = cv2.approxPolyDP(p, 1.0, True).reshape(-1, 2).astype(float)
    a, b = np.roll(q, 1, 0) - q, np.roll(q, -1, 0) - q
    la, lb = np.linalg.norm(a, axis=1), np.linalg.norm(b, axis=1)
    turn = 180 - np.degrees(np.arccos(np.clip((a * b).sum(1) / (la * lb), -1, 1)))
    sharp = q[(turn > 35) & (np.minimum(la, lb) > 8)]
    if len(sharp) < 2:
        return []
    d = np.linalg.norm(sharp[:, None] - sharp[None], axis=2)
    i, j = np.unravel_index(d.argmax(), d.shape)
    pick = [int(i), int(j)]
    if len(sharp) > 2:
        u = sharp[j] - sharp[i]
        off = np.abs(u[0] * (sharp[:, 1] - sharp[i, 1]) - u[1] * (sharp[:, 0] - sharp[i, 0]))
        pick.append(int(off.argmax()))
    return [(float(x), float(y)) for x, y in sharp[pick]]


def outside(contour, points, margin: float = 0.5) -> int:
    """Kumaşın dışında kalan taş sayısı."""
    c = np.asarray(contour, np.float32).reshape(-1, 1, 2)
    return sum(cv2.pointPolygonTest(c, (float(x), float(y)), True) < -margin for x, y in points)


# ── Dosyalar ───────────────────────────────────────────────────────────
def save_pose(cal_dir: Path, pose: FabricPose) -> None:
    cal_dir.mkdir(parents=True, exist_ok=True)
    (cal_dir / "fabric_offset.json").write_text(json.dumps(asdict(pose), indent=2), encoding="utf-8")


def load_pose(cal_dir: Path) -> FabricPose:
    p = cal_dir / "fabric_offset.json"
    if not p.is_file():
        return FabricPose()
    d = json.loads(p.read_text(encoding="utf-8"))
    return FabricPose(**{k: float(v) for k, v in d.items() if k in FabricPose.__dataclass_fields__})

"""Öğretilen taşların tek deposu: tam fotoğraf + YOLO kutuları.

    datasets/detector_labeled/<taş>/meta.json
    datasets/detector_labeled/<taş>/images/<damga>.jpg
    datasets/detector_labeled/<taş>/labels/<damga>.txt   # sınıf cx cy w h (0-1)

Sınıflar: 0 = false (ters), 1 = true (düz). İşaretlenmeyen kutular ``ignore`` olarak
gelir ve zemin rengiyle boyanır; model onları "burada taş yok" diye öğrenmez.
"""
from __future__ import annotations

import json
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2] / "datasets" / "detector_labeled"
CLASS_NAMES = {0: "false", 1: "true"}
CLASS_IDS = {name: i for i, name in CLASS_NAMES.items()}
TARGET = 100  # öğretmek için gereken düz ve ters örnek sayısı
MIN_PHOTOS = 5  # her beşinci fotoğraf sınav için ayrılır

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_\-]{0,63}$")
_TR = str.maketrans("çğıöşüâîûÇĞİÖŞÜI", "cgiosuaiucgiosui")


def stone_dir(stone_id: str) -> Path:
    if not _ID_RE.match(stone_id or ""):
        raise ValueError("Geçersiz taş kimliği.")
    return ROOT / stone_id


def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", name.translate(_TR).lower()).strip("_")
    return s[:56] or "tas"


def create_stone(name: str) -> dict[str, Any]:
    name = name.strip()
    if not name:
        raise ValueError("Taşa bir ad verin.")
    if any(s["name"].casefold() == name.casefold() for s in list_stones()):
        raise ValueError(f"«{name}» zaten var; listeden seçin.")
    base = sid = _slug(name)
    n = 2
    while (ROOT / sid).exists():
        sid, n = f"{base}_{n}", n + 1
    root = ROOT / sid
    root.mkdir(parents=True)
    meta = {"name": name, "created_at": datetime.now().astimezone().isoformat()}
    (root / "meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    return stone_info(sid)


def photos(stone_id: str) -> list[Path]:
    """Etiketi olan fotoğraflar, çekim sırasıyla."""
    root = stone_dir(stone_id)
    return [p for p in sorted((root / "images").glob("*.jpg")) if (root / "labels" / f"{p.stem}.txt").is_file()]


def stone_info(stone_id: str) -> dict[str, Any]:
    root = stone_dir(stone_id)
    if not root.is_dir():
        raise ValueError("Bu taş kayıtlı değil.")
    try:
        name = json.loads((root / "meta.json").read_text(encoding="utf-8"))["name"]
    except (OSError, ValueError, KeyError, TypeError):
        name = stone_id
    imgs = photos(stone_id)
    n = {"true": 0, "false": 0}
    for p in imgs:
        for line in (root / "labels" / f"{p.stem}.txt").read_text(encoding="utf-8").splitlines():
            if line.strip():
                n[CLASS_NAMES[int(line.split()[0])]] += 1
    return {
        "id": stone_id,
        "name": name,
        "up": n["true"],
        "down": n["false"],
        "photos": len(imgs),
        "target": TARGET,
        "ready": min(n.values()) >= TARGET and len(imgs) >= MIN_PHOTOS,
    }


def list_stones() -> list[dict[str, Any]]:
    if not ROOT.is_dir():
        return []
    return [stone_info(d.name) for d in sorted(ROOT.iterdir()) if d.is_dir() and _ID_RE.match(d.name)]


def delete_stone(stone_id: str) -> None:
    root = stone_dir(stone_id)
    if root.is_dir():
        shutil.rmtree(root)


def yolo_line(label: str, box: tuple[int, int, int, int], w: int, h: int) -> str | None:
    """Piksel kutusu → ``sınıf cx cy w h`` (0-1). Çok küçük kutu None."""
    x1, y1, x2, y2 = box
    x1, x2 = max(0, min(x1, w)), max(0, min(x2, w))
    y1, y2 = max(0, min(y1, h)), max(0, min(y2, h))
    if x2 <= x1 + 2 or y2 <= y1 + 2:
        return None
    return f"{CLASS_IDS[label]} {(x1 + x2) / 2 / w:.6f} {(y1 + y2) / 2 / h:.6f} {(x2 - x1) / w:.6f} {(y2 - y1) / h:.6f}"


def save_photo(
    stone_id: str,
    frame: np.ndarray,
    labels: list[dict[str, Any]],
    ignore: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Fotoğrafı ve kutuları kaydet, güncel sayıları döndür.

    ``labels``: ``{bx1, by1, bx2, by2, label}``; ``ignore``: ``{bx1, by1, bx2, by2}``.
    """
    stone_info(stone_id)  # kayıtlı mı
    root = stone_dir(stone_id)

    def box(b: dict[str, Any]) -> tuple[int, int, int, int]:
        return int(b["bx1"]), int(b["by1"]), int(b["bx2"]), int(b["by2"])

    h, w = frame.shape[:2]
    lines = [ln for ln in (yolo_line(b["label"], box(b), w, h) for b in labels) if ln]
    if not lines:
        raise ValueError("Önce en az bir taşı düz ya da ters diye işaretleyin.")
    image = frame
    if ignore:
        from app.vision.ai_detect import mask_excluded_boxes

        image = mask_excluded_boxes(frame, [box(b) for b in ignore])
    (root / "images").mkdir(exist_ok=True)
    (root / "labels").mkdir(exist_ok=True)
    name = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    ok, buf = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 95])
    if not ok:
        raise RuntimeError("Fotoğraf kaydedilemedi.")
    (root / "labels" / f"{name}.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (root / "images" / f"{name}.jpg").write_bytes(buf.tobytes())
    return stone_info(stone_id)


def split_photos() -> tuple[list[Path], list[Path]]:
    """(öğrenme, sınav): her taşın her beşinci fotoğrafı sınava kalır, eğitimde hiç görülmez."""
    train: list[Path] = []
    exam: list[Path] = []
    for s in list_stones():
        for i, p in enumerate(photos(s["id"])):
            (exam if i % 5 == 4 else train).append(p)
    return train, exam

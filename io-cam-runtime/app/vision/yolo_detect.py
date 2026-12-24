"""Falcon'suz tespit: kendi verinle eğitilmiş YOLO (düz/ters) + OpenCV açı/kontur.

``IO_CAM_DETECTOR=yolo`` iken ``ai_snapshot_detect`` buraya yönlenir. Falcon ve ONNX
sınıflandırıcı yüklenmez; düz/ters sınıfı doğrudan detektörden gelir. Nesne biçimi
Falcon hattıyla aynıdır, böylece job_runner / API değişmez.

Ağırlık: ``IO_CAM_YOLO_WEIGHTS`` ya da ``datasets/detector_model/best.pt``
(«Yeni taş» ekranı üretir).
"""
from __future__ import annotations

import math
import threading
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from app.vision.roi_segment import _roi_angle, _roi_silhouette

_RUNTIME_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_WEIGHTS = _RUNTIME_ROOT / "datasets" / "detector_model" / "best.pt"

FONT = cv2.FONT_HERSHEY_SIMPLEX
COL_TRUE = (0, 220, 0)
COL_FALSE = (0, 0, 255)
COL_UNK = (0, 210, 240)
COL_AXIS = (0, 140, 255)

_model: Any = None
_lock = threading.Lock()


def weights_path() -> Path:
    from app.config.settings import load_settings

    # .env'de ``IO_CAM_YOLO_WEIGHTS=  # yorum`` gibi satırlar bazen "#" ile
    # başlayan sahte path üretir — boş / yorum say.
    custom = (load_settings().yolo_weights or "").strip()
    if custom.startswith("#"):
        custom = ""
    if custom:
        p = Path(custom)
        return p if p.is_absolute() else _RUNTIME_ROOT / p
    return DEFAULT_WEIGHTS


def check(path: Path) -> Any:
    """Ağırlığı yükle ve boş kareyle dene; bozuksa hata verir."""
    from ultralytics import YOLO

    from app.config.settings import load_settings

    model = YOLO(str(path))
    if {str(v).lower() for v in model.names.values()} != {"true", "false"}:
        raise ValueError(f"Bu model düz/ters modeli değil: {path.name}")
    imgsz = load_settings().yolo_imgsz
    model.predict(np.zeros((imgsz, imgsz, 3), dtype=np.uint8), imgsz=imgsz, verbose=False)
    return model


def _load() -> Any:
    global _model
    with _lock:
        if _model is None:
            path = weights_path()
            if not path.is_file():
                raise FileNotFoundError(
                    f"Detektör ağırlığı yok: {path}. «Yeni taş» ekranından öğret "
                    "ya da IO_CAM_DETECTOR=falcon yap."
                )
            _model = check(path)
            print(f"[YOLO] detektör yüklendi: {path}", flush=True)
    return _model


def preload() -> bool:
    """Açılışta modeli yükle; başarıyı döndür (hata loga yazılır)."""
    try:
        _load()
        return True
    except Exception as e:
        print(f"[YOLO] detektör yüklenemedi: {e}", flush=True)
        return False


def reset() -> None:
    global _model
    with _lock:
        _model = None


def _box_iou(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw, ih = max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


def _dedupe_same_stone(
    dets: list[tuple[tuple[float, float, float, float], float, str]],
    *,
    iou_thresh: float = 0.35,
    center_frac: float = 0.45,
) -> list[tuple[tuple[float, float, float, float], float, str]]:
    """Aynı fiziksel taş için duz+ters (farklı sınıf) çift kutuları tek bırak.

    Ultralytics varsayılan NMS sınıf-ayrımlıdır; true/false ayrı sınıflar
    olduğu için aynı taş iki kutu alabiliyor. Güven yüksek olan kalır.
    """
    if len(dets) <= 1:
        return dets
    # yüksek güven önce; eşitlikte true tercih
    ranked = sorted(range(len(dets)), key=lambda i: (-dets[i][1], dets[i][2] != "true"))
    kept: list[int] = []
    for i in ranked:
        box_i, _, _ = dets[i]
        cx_i = (box_i[0] + box_i[2]) * 0.5
        cy_i = (box_i[1] + box_i[3]) * 0.5
        diag_i = math.hypot(box_i[2] - box_i[0], box_i[3] - box_i[1])
        dup = False
        for j in kept:
            box_j, _, _ = dets[j]
            if _box_iou(box_i, box_j) >= iou_thresh:
                dup = True
                break
            cx_j = (box_j[0] + box_j[2]) * 0.5
            cy_j = (box_j[1] + box_j[3]) * 0.5
            diag_j = math.hypot(box_j[2] - box_j[0], box_j[3] - box_j[1])
            lim = center_frac * min(diag_i, diag_j)
            if math.hypot(cx_i - cx_j, cy_i - cy_j) <= lim:
                dup = True
                break
        if not dup:
            kept.append(i)
    return [dets[i] for i in kept]


def _predict(frame: np.ndarray, imgsz: int, conf: float) -> list[tuple[tuple[float, float, float, float], float, str]]:
    """(kutu xyxy, güven, sınıf adı) listesi."""
    return run_model(_load(), frame, imgsz, conf)


def run_model(
    model: Any, frame: np.ndarray, imgsz: int, conf: float
) -> list[tuple[tuple[float, float, float, float], float, str]]:
    # agnostic_nms: true/false aynı taşta çakışınca tek kutu kalsın
    r = model.predict(
        frame,
        imgsz=imgsz,
        conf=conf,
        iou=0.45,
        agnostic_nms=True,
        max_det=100,
        verbose=False,
    )[0]
    out: list[tuple[tuple[float, float, float, float], float, str]] = []
    if r.boxes is None or len(r.boxes) == 0:
        return out
    names = r.names
    xyxy = r.boxes.xyxy.cpu().numpy()
    confs = r.boxes.conf.cpu().numpy()
    clss = r.boxes.cls.cpu().numpy().astype(int)
    for b, c, k in zip(xyxy, confs, clss):
        out.append(((float(b[0]), float(b[1]), float(b[2]), float(b[3])), float(c), str(names[int(k)]).lower()))
    return _dedupe_same_stone(out)


def _voronoi_mask(
    bx1: int, by1: int, bx2: int, by2: int, own: tuple[float, float], others: list[tuple[float, float]]
) -> np.ndarray | None:
    """Değen taşlarda komşunun kenarını eleyen, ROI boyutunda maske."""
    if not others:
        return None
    ys, xs = np.mgrid[by1:by2, bx1:bx2]
    own_d = (xs - own[0]) ** 2 + (ys - own[1]) ** 2
    other_d = np.full(own_d.shape, np.inf, dtype=np.float64)
    for ox, oy in others:
        other_d = np.minimum(other_d, (xs - ox) ** 2 + (ys - oy) ** 2)
    return (own_d <= other_d).astype(np.uint8) * 255


def detect(
    frame: np.ndarray,
    *,
    max_stones: int = 10,
    exclude_boxes: list[tuple[int, int, int, int]] | None = None,
    thresh_val: int = 0,
    invert_threshold: bool = True,
    use_pca_angle: bool = True,
    is_symmetric: bool = True,
    draw: bool = True,
    block_size: int = 31,
    c_val: int = 8,
) -> tuple[list[dict[str, Any]], np.ndarray, str]:
    """``ai_snapshot_detect`` ile aynı dönüş: (nesneler, görüntü, metin)."""
    from app.config.settings import load_settings

    t0 = time.perf_counter()
    cfg = load_settings()
    img_h, img_w = frame.shape[:2]
    out = frame.copy() if draw else frame
    max_stones = max(1, int(max_stones))

    src = frame
    if exclude_boxes:
        from app.vision.ai_detect import mask_excluded_boxes

        src = mask_excluded_boxes(frame, exclude_boxes)
    dets = _predict(src, cfg.yolo_imgsz, cfg.yolo_conf)
    t_pred = time.perf_counter() - t0

    # Komşu taşlar Voronoi için tüm kutulardan; dönenler: düz önce, sonra güvene göre.
    centers = [((b[0] + b[2]) / 2, (b[1] + b[3]) / 2) for b, _, _ in dets]
    order = sorted(range(len(dets)), key=lambda i: (dets[i][2] != "true", -dets[i][1]))
    objects: list[dict[str, Any]] = []
    for rank, i in enumerate(order[:max_stones], 1):
        (x1f, y1f, x2f, y2f), conf, cls_name = dets[i]
        bx1, by1 = max(0, int(round(x1f))), max(0, int(round(y1f)))
        bx2, by2 = min(img_w, int(round(x2f))), min(img_h, int(round(y2f)))
        if bx2 <= bx1 + 2 or by2 <= by1 + 2:
            continue
        cx, cy = int(round((bx1 + bx2) / 2)), int(round((by1 + by2) / 2))
        others = [c for j, c in enumerate(centers) if j != i]
        vmask = _voronoi_mask(bx1, by1, bx2, by2, (float(cx), float(cy)), others)
        angle, ang_contour = _roi_angle(
            frame, bx1, by1, bx2, by2,
            thresh_val=thresh_val, block_size=block_size, c_val=c_val,
            invert=invert_threshold, use_pca=use_pca_angle, is_symmetric=is_symmetric,
            own_center=(float(cx), float(cy)), other_centers=others, voronoi_mask=vmask,
        )
        contour_local = _roi_silhouette(
            frame, bx1, by1, bx2, by2,
            own_center=(float(cx), float(cy)), other_centers=others, voronoi_mask=vmask,
        )
        if contour_local is None:
            contour_local = ang_contour
        contour: list[list[int]] | None = None
        if contour_local is not None and len(contour_local) >= 3:
            try:
                peri = float(cv2.arcLength(contour_local, True))
                pts = cv2.approxPolyDP(
                    contour_local.astype(np.float32), max(0.8, 0.004 * peri), True
                ).reshape(-1, 2)
                if len(pts) > 64:
                    pts = pts[np.linspace(0, len(pts) - 1, 64).astype(np.int32)]
                contour = [[int(round(float(px))) + bx1, int(round(float(py))) + by1] for px, py in pts]
            except Exception:
                contour = None

        orientation = cls_name if cls_name in ("true", "false") else "uncertain"
        bw, bh = bx2 - bx1, by2 - by1
        objects.append({
            "id": rank, "index": rank,
            "x": float(cx), "y": float(cy), "cx": cx, "cy": cy,
            "w": int(bw), "h": int(bh), "area": int(bw * bh),
            "angle": round(float(angle), 1),
            "orientation": orientation,
            "orientation_confidence": round(conf, 3),
            "score": round(conf, 3),
            "bx1": bx1, "by1": by1, "bx2": bx2, "by2": by2,
            "contour": contour,
        })

    if draw:
        for o in objects:
            col = {"true": COL_TRUE, "false": COL_FALSE}.get(o["orientation"], COL_UNK)
            cv2.rectangle(out, (o["bx1"], o["by1"]), (o["bx2"], o["by2"]), col, 2)
            cv2.circle(out, (o["cx"], o["cy"]), 5, (0, 60, 255), -1)
            length = max(10, min(o["w"], o["h"]) // 2 - 5)
            rad = math.radians(o["angle"])
            cv2.arrowedLine(
                out, (o["cx"], o["cy"]),
                (int(o["cx"] + length * math.cos(rad)), int(o["cy"] + length * math.sin(rad))),
                COL_AXIS, 2, tipLength=0.2,
            )
            tag = {"true": "duz", "false": "ters"}.get(o["orientation"], "?")
            label = f"#{o['id']} {tag} {o['score']:.2f} {int(round(o['angle']))}"
            cv2.putText(out, label, (o["bx1"], max(14, o["by1"] - 6)), FONT, 0.45, (0, 0, 0), 3, cv2.LINE_AA)
            cv2.putText(out, label, (o["bx1"], max(14, o["by1"] - 6)), FONT, 0.45, col, 1, cv2.LINE_AA)

    total = time.perf_counter() - t0
    print(
        f"[TIMING] yolo_detect: {total * 1000:.0f} ms (infer={t_pred * 1000:.0f} ms) "
        f"adet={len(dets)} donen={len(objects)}",
        flush=True,
    )
    return objects, out, "yolo"

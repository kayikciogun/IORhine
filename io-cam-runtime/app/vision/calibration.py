from __future__ import annotations

import json
import math
from pathlib import Path

import cv2
import numpy as np


class HomographyCalibrationError(Exception):
    pass


def homography_path(cal_dir: Path) -> Path:
    return cal_dir / "homography.npy"


def fabric_offset_path(cal_dir: Path) -> Path:
    return cal_dir / "fabric_offset.json"


def load_homography(cal_dir: Path) -> np.ndarray | None:
    p = homography_path(cal_dir)
    if not p.is_file():
        return None
    return np.load(p)


def _homography_info_path(cal_dir: Path) -> Path:
    return cal_dir / "homography.json"


def load_homography_info(cal_dir: Path) -> dict:
    """Kalibrasyonun yapıldığı kare boyu ve tahta kalınlığı. Eski kayıtlarda boş."""
    p = _homography_info_path(cal_dir)
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}


def save_homography(cal_dir: Path, matrix: np.ndarray, frame_shape, board_mm: float = 0.0) -> None:
    cal_dir.mkdir(parents=True, exist_ok=True)
    np.save(homography_path(cal_dir), matrix)
    info = {"width": int(frame_shape[1]), "height": int(frame_shape[0]), "board_mm": float(board_mm)}
    _homography_info_path(cal_dir).write_text(json.dumps(info, indent=2), encoding="utf-8")


def frame_size_error(cal_dir: Path, frame_shape) -> str | None:
    """Kare, kalibrasyondakiyle aynı boyda değilse taşlar yanlış yerde görünür."""
    info = load_homography_info(cal_dir)
    want, got = (info.get("width"), info.get("height")), (frame_shape[1], frame_shape[0])
    if not info or want == got:
        return None
    return (
        f"Kamera {got[0]}×{got[1]} görüntü veriyor, konumu {want[0]}×{want[1]} ile hesaplanmıştı. "
        "Ayarlar → Konum'dan kamera konumunu yeniden hesaplayın"
    )


def shift_to_height(
    x: float, y: float, below: tuple[float, float], camera_z: float, plane_z: float, z: float
) -> tuple[float, float, float]:
    """Kalibrasyon düzleminde okunan noktayı gerçek yüksekliğine taşı.

    Kamera eğik baktığı için yüksekteki taş, kameranın tam altından (``below``) uzağa kaymış
    görünür. Dönen üçüncü değer ölçek: taşın düzlemde okunan boyu da aynı oranda büyüktür.
    """
    k = (camera_z - z) / (camera_z - plane_z)
    return below[0] + (x - below[0]) * k, below[1] + (y - below[1]) * k, k


def load_fabric_offset(cal_dir: Path) -> tuple[float, float]:
    p = fabric_offset_path(cal_dir)
    if not p.is_file():
        return 0.0, 0.0
    data = json.loads(p.read_text(encoding="utf-8"))
    return float(data.get("dx", 0)), float(data.get("dy", 0))


def save_fabric_offset(cal_dir: Path, dx: float, dy: float) -> None:
    cal_dir.mkdir(parents=True, exist_ok=True)
    fabric_offset_path(cal_dir).write_text(
        json.dumps({"dx": dx, "dy": dy}, indent=2),
        encoding="utf-8",
    )


def pixel_to_robot(u: float, v: float, H: np.ndarray) -> tuple[float, float]:
    pt = np.array([[[u, v]]], dtype=np.float32)
    mapped = cv2.perspectiveTransform(pt, H)[0]
    return float(mapped[0][0]), float(mapped[0][1])


def hidden_mm(h: np.ndarray, frame_shape, rect: tuple[float, float, float, float]) -> float:
    """``rect`` (x1, x2, y1, y2) alanının görüntüye sığmayan en büyük taşması, mm. 0 = hepsi görünür."""
    x1, x2, y1, y2 = rect
    corners = np.array([[[x1, y1]], [[x2, y1]], [[x2, y2]], [[x1, y2]]], dtype=np.float64)
    px = cv2.perspectiveTransform(corners, np.linalg.inv(np.asarray(h, dtype=np.float64))).reshape(-1, 2)
    inside = np.clip(px, 0, [frame_shape[1] - 1, frame_shape[0] - 1])
    back = cv2.perspectiveTransform(inside.reshape(-1, 1, 2), np.asarray(h, dtype=np.float64)).reshape(-1, 2)
    return float(np.max(np.linalg.norm(back - corners.reshape(-1, 2), axis=1)))


def pixel_angle_to_robot(u: float, v: float, angle_deg: float, H: np.ndarray) -> float:
    """(u, v) noktasındaki görüntü açısını robot XY açısına çevir (derece, 0–360).

    Görüntüde y aşağı bakar ve kamera dönük olabilir; açı olduğu gibi kullanılırsa
    taş ters yöne döner. Yön, homography üzerinden küçük bir adımla taşınır.
    """
    rad = math.radians(angle_deg)
    du, dv = math.cos(rad), math.sin(rad)
    pts = np.array([[[u - du, v - dv]], [[u + du, v + dv]]], dtype=np.float64)
    a, b = cv2.perspectiveTransform(pts, np.asarray(H, dtype=np.float64)).reshape(-1, 2)
    return math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 360.0


def _fit_board_to_robot(
    board: np.ndarray, robot: np.ndarray, max_error_mm: float
) -> tuple[np.ndarray, np.ndarray]:
    """Ölçeksiz (yansıma serbest) en iyi R, t: robot = R·board + t."""
    bc, rc = board.mean(axis=0), robot.mean(axis=0)
    u, _s, vt = np.linalg.svd((board - bc).T @ (robot - rc))
    rot = (u @ vt).T
    t = rc - rot @ bc
    err = float(np.max(np.linalg.norm(board @ rot.T + t - robot, axis=1)))
    if err > max_error_mm:
        raise HomographyCalibrationError(
            f"Robot noktaları tahtayla uyuşmuyor (en büyük sapma {err:.2f} mm > "
            f"{max_error_mm:g} mm). Kare boyutunu, köşe sayılarını ve üç noktanın sırasını kontrol edin."
        )
    return rot, t


def calibrate_homography_from_frame(
    frame: np.ndarray,
    chessboard_cols: int,
    chessboard_rows: int,
    square_size_mm: float,
    robot_points: tuple[
        tuple[float, float], tuple[float, float], tuple[float, float]
    ],
    *,
    max_point_error_mm: float = 1.0,
) -> tuple[np.ndarray, float]:
    """
    Detect chessboard inner corners and compute pixel→robot (mm) homography.

    chessboard_cols / chessboard_rows: inner corner counts (OpenCV patternSize).
    robot_points: nozülle gidilip okunan robot XY — kamera görüntüsündeki
    sol-üst, sağ-üst ve sol-alt iç köşe (bu sırayla).
    Returns (H, mean_reprojection_error_mm).
    """
    if frame.ndim == 3:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    else:
        gray = frame

    pattern_size = (chessboard_cols, chessboard_rows)
    flags = cv2.CALIB_CB_ADAPTIVE_THRESH + cv2.CALIB_CB_NORMALIZE_IMAGE
    found, corners = cv2.findChessboardCorners(gray, pattern_size, flags)
    if not found or corners is None:
        raise HomographyCalibrationError(
            f"Chessboard {chessboard_cols}x{chessboard_rows} not found in frame"
        )

    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 0.001)
    corners = cv2.cornerSubPix(gray, corners, (11, 11), (-1, -1), criteria)

    objp = np.zeros((chessboard_rows * chessboard_cols, 3), np.float32)
    grid = np.mgrid[0:chessboard_cols, 0:chessboard_rows].T.reshape(-1, 2)
    objp[:, :2] = grid * square_size_mm

    # OpenCV'nin başlangıç köşesi tahtanın duruşuna göre değişir; operatörün üç
    # noktasını sıraya göre değil, görüntüdeki yerine göre eşle.
    px = corners.reshape(-1, 2)
    last_col, last_row = chessboard_cols - 1, (chessboard_rows - 1) * chessboard_cols
    outer = [0, last_col, last_row, last_row + last_col]
    score = {
        "sol-üst": lambda p: p[0] + p[1],
        "sağ-üst": lambda p: -p[0] + p[1],
        "sol-alt": lambda p: p[0] - p[1],
    }
    picked = [min(outer, key=lambda i: f(px[i])) for f in score.values()]
    if len(set(picked)) != 3:
        raise HomographyCalibrationError(
            "Tahta görüntüde çok eğik; kenarlarını görüntü kenarına yaklaşık paralel koyun"
        )
    rot, t = _fit_board_to_robot(
        objp[picked, :2].astype(np.float64),
        np.asarray(robot_points, dtype=np.float64),
        max_point_error_mm,
    )
    objp[:, :2] = objp[:, :2] @ rot.T + t

    H, mask = cv2.findHomography(px, objp[:, :2], cv2.RANSAC, 5.0)
    if H is None:
        raise HomographyCalibrationError("findHomography failed")

    projected = cv2.perspectiveTransform(corners.reshape(-1, 1, 2), H)
    errors = np.linalg.norm(projected.reshape(-1, 2) - objp[:, :2], axis=1)
    mean_err = float(np.mean(errors))
    return H, mean_err

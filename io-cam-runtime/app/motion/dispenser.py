"""Kafadaki şırınganın ve lazerin ölçülen ayarları: şırınga ya da iğne değişince yeniden bulunur."""
from __future__ import annotations

import json
from pathlib import Path

from app.config.settings import settings

FIELDS = (
    "kl_dot_s", "kl_needle_dx", "kl_needle_dy", "kl_needle_gap", "kl_syringe_dots",
    "kl_laser_dx", "kl_laser_dy",
)


def dispenser_config() -> dict:
    return {k: getattr(settings, k) for k in FIELDS}


def load_dispenser(cal_dir: Path) -> None:
    path = cal_dir / "dispenser.json"
    if path.is_file():
        saved = json.loads(path.read_text(encoding="utf-8"))
        for k in FIELDS:
            if k in saved:
                setattr(settings, k, type(getattr(settings, k))(saved[k]))


def save_dispenser(cal_dir: Path, values: dict) -> dict:
    for k in FIELDS:
        if values.get(k) is not None:
            setattr(settings, k, values[k])
    cal_dir.mkdir(parents=True, exist_ok=True)
    (cal_dir / "dispenser.json").write_text(json.dumps(dispenser_config(), indent=2), encoding="utf-8")
    return dispenser_config()

"""Taş modelini öğret, eskisiyle karşılaştır, kullan ya da geri al.

Eğitim ayrı süreçte koşar ve çalışan modele dokunmaz::

    datasets/detector_model/best.pt        # makinenin kullandığı
    datasets/detector_model/previous.pt    # bir önceki (geri al)
    datasets/detector_model/data/          # eski taşların verisi; yeni taş eskisini unutturmasın
    datasets/detector_model/new/           # son eğitim: status.json, best.pt, log.txt

Komut satırından: ``python -m app.vision.stone_train`` (io-cam-runtime klasöründen).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from app.vision import stone_data

_RUNTIME = Path(__file__).resolve().parents[2]
MODEL_DIR = _RUNTIME / "datasets" / "detector_model"
BASE_WEIGHTS = _RUNTIME / "old" / "weights" / "yolo26n.pt"
EPOCHS = 30

_lock = threading.Lock()
_proc: subprocess.Popen | None = None


def _new() -> Path:
    return MODEL_DIR / "new"


def _write(data: dict[str, Any]) -> None:
    path = _new() / "status.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    for _ in range(20):  # Windows: okuyan varken değiştirme kısa süre reddedilebilir
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            threading.Event().wait(0.05)
    os.replace(tmp, path)


def _read(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _worker(st: dict[str, Any]) -> Any:
    """Eğitim süreci hâlâ koşuyorsa psutil süreci (runtime yeniden başlasa da bulunur)."""
    import psutil

    if _proc is not None and _proc.poll() is not None and _proc.pid == st.get("pid"):
        return None
    try:
        p = psutil.Process(int(st["pid"]))
        alive = p.is_running() and p.status() != psutil.STATUS_ZOMBIE
        return p if alive and abs(p.create_time() - float(st["pid_time"])) < 2 else None
    except (psutil.Error, KeyError, TypeError, ValueError):
        return None


def state() -> dict[str, Any]:
    """Ekranın gördüğü durum. phase: idle | running | done | error."""
    st = _read(_new() / "status.json")
    phase = st.get("phase", "idle")
    if phase == "running" and _worker(st) is None:
        st = _read(_new() / "status.json")  # tam bu sırada bitmiş olabilir
        phase = st.get("phase", "idle")
        if phase == "running":
            phase, st["message"] = "error", "Eğitim yarıda kesildi. Yeniden başlatın."
    return {
        "phase": phase,
        "epoch": st.get("epoch", 0),
        "epochs": st.get("epochs", EPOCHS),
        "message": st.get("message", ""),
        "result": st.get("result") if phase == "done" else None,
        "in_use": bool(st.get("in_use")),
        "can_undo": (MODEL_DIR / "previous.pt").is_file(),
    }


def running() -> bool:
    return state()["phase"] == "running"


def start(stone_id: str, epochs: int = EPOCHS) -> dict[str, Any]:
    global _proc
    info = stone_data.stone_info(stone_id)
    if not info["ready"]:
        raise ValueError(
            f"En az {stone_data.TARGET} düz, {stone_data.TARGET} ters ve {stone_data.MIN_PHOTOS} fotoğraf gerekli."
        )
    import psutil

    with _lock:
        if running():
            raise ValueError("Eğitim zaten sürüyor.")
        shutil.rmtree(_new(), ignore_errors=True)
        _new().mkdir(parents=True, exist_ok=True)
        with (_new() / "log.txt").open("wb") as log:
            _proc = subprocess.Popen(
                [sys.executable, "-m", "app.vision.stone_train", "--epochs", str(epochs), "--wait"],
                cwd=str(_RUNTIME), stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT,
            )
        # Önce durum dosyası, sonra "başla": çocuk bizim yazdığımızın üstüne yazar, tersi olmaz.
        _write({
            "phase": "running", "epoch": 0, "epochs": epochs, "message": "Hazırlanıyor",
            "pid": _proc.pid, "pid_time": psutil.Process(_proc.pid).create_time(),
        })
        assert _proc.stdin is not None
        _proc.stdin.write(b"\n")
        _proc.stdin.close()
    return state()


def cancel() -> dict[str, Any]:
    import psutil

    with _lock:
        st = _read(_new() / "status.json")
        p = _worker(st) if st.get("phase") == "running" else None
        if p is not None:
            try:
                family = [*p.children(recursive=True), p]
            except psutil.Error:
                family = [p]
            for q in family:
                try:
                    q.kill()
                except psutil.Error:
                    pass
            psutil.wait_procs(family, timeout=5)
            _write({"phase": "idle"})
    return state()


def _swap_in(weights: Path) -> None:
    """``weights`` dosyasını çalışan model yap. Yüklenmezse eskisi yerinde kalır."""
    from app.config.settings import load_settings
    from app.vision import yolo_detect

    if load_settings().detector != "yolo":
        raise ValueError("Makine şu an Falcon ile çalışıyor. .env dosyasında IO_CAM_DETECTOR=yolo yapın.")
    best, prev = MODEL_DIR / "best.pt", MODEL_DIR / "previous.pt"
    if yolo_detect.weights_path().resolve() != best.resolve():
        raise ValueError(".env dosyasındaki IO_CAM_YOLO_WEIGHTS başka bir modeli gösteriyor. O satırı boşaltın.")
    incoming, keep = MODEL_DIR / "incoming.pt", MODEL_DIR / "keep.pt"
    shutil.copy2(weights, incoming)
    yolo_detect.check(incoming)  # bozuk dosya çalışan modele hiç dokunmadan burada kalır
    if best.is_file():
        shutil.copy2(best, keep)
        os.replace(incoming, best)
        os.replace(keep, prev)
    else:
        os.replace(incoming, best)
    yolo_detect.reset()
    if not yolo_detect.preload():
        raise RuntimeError("Yeni model yüklenemedi. «Geri al» ile eskisine dönün.")


def use_new() -> dict[str, Any]:
    with _lock:
        st = state()
        if st["phase"] != "done" or st["in_use"]:
            raise ValueError("Kullanılacak yeni bir model yok.")
        _swap_in(_new() / "best.pt")
        _write({**_read(_new() / "status.json"), "in_use": True})
    return state()


def undo() -> dict[str, Any]:
    """Bir önceki modele dön. İkinci basış yenisine geri döner."""
    with _lock:
        if running():
            raise ValueError("Eğitim sürerken model değiştirilemez.")
        prev = MODEL_DIR / "previous.pt"
        if not prev.is_file():
            raise ValueError("Geri dönülecek model yok.")
        _swap_in(prev)
        st = _read(_new() / "status.json")
        if st.get("phase") == "done":
            _write({**st, "in_use": not st.get("in_use")})
    return state()


# ---- eğitim süreci ---------------------------------------------------------


def _labels_of(img: Path) -> list[tuple[str, tuple[float, float, float, float]]]:
    """[(sınıf, 0-1 xyxy)]; etiket yolu ultralytics kuralıyla: son /images/ → /labels/."""
    a, b = img.as_posix().rsplit("/images/", 1)
    out = []
    for line in Path(f"{a}/labels/{b}").with_suffix(".txt").read_text(encoding="utf-8").splitlines():
        if line.strip():
            c, x, y, w, h = line.split()[:5]
            x, y, w, h = float(x), float(y), float(w), float(h)
            out.append((stone_data.CLASS_NAMES[int(c)], (x - w / 2, y - h / 2, x + w / 2, y + h / 2)))
    return out


def score(predict: Any, images: list[Path], min_conf: float) -> dict[str, Any]:
    """Üretimdeki güven sınırıyla sınav.

    found: düz taşların kaçı alınabilir bulundu. wrong: alınacak denilenlerin kaçı düz taş değil.
    """
    import cv2

    from app.vision.yolo_detect import _box_iou

    up = found = picked = wrong = 0
    for p in images:
        img = cv2.imread(str(p))
        h, w = img.shape[:2]
        truth = [
            (x1 * w, y1 * h, x2 * w, y2 * h) for c, (x1, y1, x2, y2) in _labels_of(p) if c == "true"
        ]
        up += len(truth)
        for box, conf, cls in predict(img):
            if cls != "true" or conf < min_conf:
                continue
            picked += 1
            hit = max(truth, key=lambda t: _box_iou(t, box), default=None)
            if hit is not None and _box_iou(hit, box) >= 0.5:
                truth.remove(hit)
                found += 1
            else:
                wrong += 1
    return {
        "photos": len(images), "up": up,
        "found": round(100 * found / up) if up else None,
        "wrong": round(100 * wrong / picked) if picked else None,
    }


def _train(epochs: int) -> None:
    import torch
    from ultralytics import YOLO

    from app.config.settings import load_settings
    from app.vision import yolo_detect

    cfg = load_settings()
    new = _new()
    new.mkdir(parents=True, exist_ok=True)
    st = _read(new / "status.json")

    def say(**kw: Any) -> None:
        st.update(kw)
        _write(st)

    def old(split: str) -> list[Path]:
        return sorted((MODEL_DIR / "data" / "images" / split).glob("*.jpg"))

    train, exam = stone_data.split_photos()
    if not train or not exam:
        raise ValueError("Yeterli fotoğraf yok.")
    old_train, old_exam = old("train"), old("val")
    # Birkaç yeni fotoğraf yüzlerce eskinin içinde kaybolmasın: yeniler en çok 10 kez tekrarlanır.
    repeat = max(1, min(10, len(old_train) // (2 * len(train))))
    for name, items in (("train", train * repeat + old_train), ("val", exam + old_exam)):
        (new / f"{name}.txt").write_text("\n".join(p.resolve().as_posix() for p in items) + "\n", encoding="utf-8")
    (new / "data.yaml").write_text(
        f"path: {new.resolve().as_posix()}\ntrain: train.txt\nval: val.txt\nnames:\n"
        # Tırnak şart: çıplak true/false YAML'da mantıksal değer olur.
        + "".join(f'  {k}: "{v}"\n' for k, v in stone_data.CLASS_NAMES.items()),
        encoding="utf-8",
    )
    device = "0" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu"
    current = yolo_detect.weights_path()
    base = current if current.is_file() else BASE_WEIGHTS if BASE_WEIGHTS.is_file() else Path("yolo26n.pt")
    # Ultralytics'in ön denetimi yolo26n.pt'yi çalışma klasöründe arar; yoksa internetten indirir.
    base = base.resolve() if base.is_file() else base
    if BASE_WEIGHTS.is_file():
        shutil.copy2(BASE_WEIGHTS, new / "yolo26n.pt")
    os.chdir(new)

    model = YOLO(str(base))
    model.add_callback(
        "on_train_epoch_start",
        lambda t: say(phase="running", epoch=t.epoch, epochs=t.epochs, message="Öğreniyor"),
    )
    model.train(
        data=str(new / "data.yaml"), epochs=epochs, imgsz=cfg.yolo_imgsz, batch=8, device=device,
        project=str(new), name="run", exist_ok=True, patience=10, workers=2, plots=False,
        flipud=0.5, degrees=180.0,  # üstten çekim: taş her yöne dönük olabilir
    )
    say(epoch=st.get("epochs", epochs), message="Eskisiyle karşılaştırılıyor")
    best = Path(model.trainer.best)

    def exam_of(weights: Path) -> dict[str, Any]:
        m = yolo_detect.check(weights)

        def predict(img: Any) -> Any:
            return yolo_detect.run_model(m, img, cfg.yolo_imgsz, cfg.yolo_conf)

        return {
            "stones": score(predict, exam, cfg.pick_min_confidence),
            "old_stones": score(predict, old_exam, cfg.pick_min_confidence) if old_exam else None,
        }

    result = {"new": exam_of(best), "current": exam_of(current) if current.is_file() else None}
    shutil.copy2(best, new / "best.pt")
    say(phase="done", message="", result=result, finished_at=datetime.now().astimezone().isoformat())


def main() -> None:
    import argparse
    import traceback

    ap = argparse.ArgumentParser(description="Taş modelini öğret (çalışan modeli değiştirmez)")
    ap.add_argument("--epochs", type=int, default=EPOCHS)
    ap.add_argument("--wait", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args()
    if args.wait:
        sys.stdin.readline()
    else:  # elle çalıştırma: ekran da bu eğitimi görsün
        import psutil

        if running():
            sys.exit("Eğitim zaten sürüyor.")
        shutil.rmtree(_new(), ignore_errors=True)
        _new().mkdir(parents=True, exist_ok=True)
        _write({"phase": "running", "epochs": args.epochs, "pid": os.getpid(),
                "pid_time": psutil.Process().create_time()})
    try:
        _train(args.epochs)
    except Exception as e:
        traceback.print_exc()
        msg = "Ekran kartının belleği yetmedi." if "out of memory" in str(e).lower() else str(e)
        _write({"phase": "error", "message": msg[:300]})
        raise SystemExit(1) from e
    print(json.dumps(_read(_new() / "status.json").get("result"), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

from __future__ import annotations

import threading
import time

import numpy as np

from app.config.settings import settings
from app.runtime.camera_sources import (
    CameraSourceConfig,
    FrameSource,
    create_frame_source,
    load_saved_config,
)


STALE_S = 2.0  # bundan eski kare canlı görüntü sayılmaz


class Camera:
    """Threaded USB capture camera."""

    def __init__(
        self,
        config: CameraSourceConfig | None = None,
        *,
        mock: bool = False,
    ):
        self._config = config
        self.mock = mock
        # P3-D32: ``on_reopen`` kaldırıldı — unused param (zero callers passed it).
        self._source: FrameSource | None = None
        self._latest: np.ndarray | None = None
        self._latest_ts: float = 0.0
        self._lock = threading.Lock()
        # OpenCV/DirectShow aynı anda iki open kaldırmaz — select+thread yarışını kes.
        self._open_lock = threading.Lock()
        self._stop = threading.Event()
        self._reopen = threading.Event()
        self._thread: threading.Thread | None = None
        self._error = ""
        self._read_failures = 0
        # Kamera açılır/değişir açılmaz ilk kareler karanlık/bulanık olabilir
        # (otomatik pozlama/odak henüz oturmadı). Bu sayaç ``_open_source``'da
        # sıfırlanır, her başarılı okumada artar — ``is_warm`` eşiğe ulaşana
        # kadar VLM'e gönderilmemesi gereken kareyi işaretler.
        self._frames_since_open = 0
        self._warmup_frames = 5
        self._opened: CameraSourceConfig | None = None  # şu an açık olan kaynak

    @property
    def config(self) -> CameraSourceConfig | None:
        return self._config

    def open(self) -> None:
        # Sessiz fail fix (P1-10): eskiden exception'u yutup sadece ``_error``
        # set ediyordu; çağıran kod (ws.py, calibration.py) ``open()`` başarılı
        # sanıp sahte kare ile devam ediyordu → yanıltıcı kalibrasyon. Artık
        # hatayı yeniden fırlat; thread yine de başlatılır (yeniden deneme için).
        # select_source(deferred) ile aynı anda thread reopen yapmasın.
        self._reopen.clear()
        if self.is_live and self._opened == self._config:
            return  # aynı kamera zaten görüntü veriyor; kapatıp açmak saniyeler kaybettirir
        try:
            self._open_source()
        except Exception as e:
            with self._lock:
                self._error = str(e)
            self._start_thread()
            raise
        # P2-fix: başarılı open'da da arka plan thread'i başlat — yoksa
        # ``_latest`` hiç dolmaz ve ``capture()`` hata verir.
        self._start_thread()

    def _open_source(self, *, only_if_closed: bool = False) -> None:
        with self._open_lock:
            if only_if_closed and self._source is not None:
                return  # beklerken başka bir iş parçacığı açtı
            cfg = self._config
            if cfg is None and not self.mock:
                saved = load_saved_config(settings.calibration_dir)
                cfg = saved or CameraSourceConfig(kind="usb", source_id="0")
                self._config = cfg

            if self.mock:
                cfg = CameraSourceConfig(kind="mock", source_id="mock")

            self.close_source_only()
            time.sleep(0.05)
            try:
                source = create_frame_source(  # type: ignore[arg-type]
                    cfg, mock_hardware=self.mock, size=(settings.camera_width, settings.camera_height)
                )
                source.open()
                # Açılış bitmeden yayımlama: okuma döngüsü yarım kaynağı görmesin.
                self._source = source
                self._opened = self._config
                with self._lock:
                    self._latest = None
                    self._error = ""
                    self._frames_since_open = 0
            except Exception as e:
                with self._lock:
                    self._error = str(e)
                raise

    def close_source_only(self) -> None:
        if self._source is not None:
            try:
                self._source.close()
            except Exception:
                pass
            self._source = None
        self._opened = None

    def _start_thread(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def select_source(self, config: CameraSourceConfig, *, deferred: bool = True) -> None:
        """Yeni cihaz seç. ``deferred=False``: sadece config; ``open()`` çağıran senkron açar."""
        self._config = config
        if deferred:
            self._reopen.set()

    def _loop(self) -> None:
        interval = 1.0 / max(settings.camera_idle_fps, 1.0)
        while not self._stop.is_set():
            t0 = time.monotonic()

            if self._reopen.is_set():
                self._reopen.clear()
                self._read_failures = 0
                try:
                    self._open_source()
                    # P3-D32: on_reopen callback kaldırıldı (unused)
                except Exception:
                    pass

            try:
                if self._source is None:
                    self._open_source(only_if_closed=True)
                source = self._source
                ok, frame = source.read() if source else (False, None)
                if source is not self._source:
                    continue  # okurken kamera değişti: eski kameranın karesini kullanma
                if ok and frame is not None:
                    self._read_failures = 0
                    with self._lock:
                        self._latest = frame
                        self._latest_ts = time.monotonic()
                        self._error = ""
                        if self._frames_since_open < self._warmup_frames:
                            self._frames_since_open += 1
                else:
                    self._read_failures += 1
                    with self._lock:
                        self._error = self._error or "Frame okunamadı"
                    # Continuity Camera: birkaç hata sonra yeniden aç.
                    if self._read_failures >= 8:
                        self._read_failures = 0
                        try:
                            self._open_source()
                        except Exception as e:
                            with self._lock:
                                self._error = str(e)
                        time.sleep(0.3)
            except Exception as e:
                self._read_failures += 1
                with self._lock:
                    self._error = str(e)
                if self._read_failures >= 8:
                    self._read_failures = 0
                    try:
                        self._open_source()
                    except Exception:
                        time.sleep(0.5)

            elapsed = time.monotonic() - t0
            # Min sleep 0 — capture thread ne kadar hızlı okuyabilirse o kadar.
            # 20ms alt sınır duplicate frame'lere sebep oluyordu (50 FPS cap).
            time.sleep(max(0.0, interval - elapsed))

    def capture(self) -> np.ndarray:
        """Son kareyi döndürür; VideoCapture yalnızca arka plan thread'inde okunur.

        Henüz geçerli kare yoksa ``RuntimeError`` fırlatır (sahte mock görüntü yok).
        ``is_live`` ile çağıran kod kare hazır mı bakabilir.
        """
        with self._lock:
            if self._fresh():
                return self._latest.copy()  # type: ignore[union-attr]
            err = self._error or "Kamera frame yok"
        raise RuntimeError(err)

    def capture_after(self, t: float, timeout: float = 1.0) -> np.ndarray:
        """``time.monotonic()`` olarak ``t`` anından sonra okunan ilk kareyi döndür."""
        end = max(t, time.monotonic()) + timeout
        while time.monotonic() < end:
            with self._lock:
                if self._latest is not None and self._latest_ts >= t:
                    return self._latest.copy()
            time.sleep(0.005)
        raise RuntimeError(self.error or "Kamera yeni kare vermiyor")

    def capture_ready(self, timeout: float = 5.0) -> np.ndarray:
        """Kamera yeni açıldıysa pozlama oturana kadar bekle, sonra taze kare döndür."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.is_warm:
                return self.capture_after(time.monotonic(), timeout=max(0.2, end - time.monotonic()))
            time.sleep(0.02)
        raise RuntimeError(self.error or "Kamera görüntü vermiyor")

    def _fresh(self) -> bool:
        """Kablo çıkınca son kare bellekte kalır; eski kare canlı sayılmaz."""
        return self._latest is not None and time.monotonic() - self._latest_ts < STALE_S

    @property
    def is_live(self) -> bool:
        """Kamera şu an görüntü veriyor mu?"""
        with self._lock:
            return self._fresh()

    @property
    def is_warm(self) -> bool:
        """Kamera açılışından/değişiminden sonra yeterli kare okundu mu?

        Otomatik pozlama/odak ilk karelerde henüz oturmamış olabilir — bu
        sırada VLM'e gönderilen kare karanlık/bulanık gelip yanlışlıkla
        "taş yok" (absence) sonucu üretebilir.
        """
        with self._lock:
            return self._frames_since_open >= self._warmup_frames

    def close(self) -> None:
        self._stop.set()
        self._reopen.set()
        if self._thread:
            self._thread.join(timeout=1.5)
        self.close_source_only()

    @property
    def error(self) -> str:
        with self._lock:
            return self._error

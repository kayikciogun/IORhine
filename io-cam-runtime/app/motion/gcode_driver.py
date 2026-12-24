from __future__ import annotations

import asyncio
import re
import threading
import time
from typing import Protocol


class MarlinError(RuntimeError):
    pass


class MotionHalted(MarlinError):
    """E-stop sonrası: home() çağrılana kadar hiçbir komut gönderilmez."""


# P2-A4: precise error detection. Eski ``"error" in low`` çok agresif —
# comment'lerde ``error`` geçen komutları yanlış pozitif yapardı. Marlin 2.1+
# ``!!`` prefix ile hard-fault bildirir; ``Resend:`` checksum mismatch'tir.
_ERR_RE = re.compile(r"(?:^|\s)(?:error|!{2}|resend:\s*\d+)", re.IGNORECASE)


class SerialLike(Protocol):
    def write(self, data: bytes) -> int: ...
    def readline(self) -> bytes: ...
    def reset_input_buffer(self) -> None: ...


class GcodeDriver:
    """Send-and-wait Marlin G-code over serial.

    Güvenlik: ``send()`` her zaman sonunda bir ``ok`` satırı bekler. Kart takılırsa
    veya yanıt gelmezse sonsuz döngüye girmek yerine ``settings.serial_timeout_s``
    (varsayılan 10 s) içinde ``MarlinError`` fırlatır. M400 / G4 gibi hareket/dwell
    komutları yüzlerce ms sürebilir; timeout en azından ``vacuum_on_dwell_s +
    rotation_feed_time + safe margin`` kadar olmalıdır.
    """

    # Klipper hatadan ("!! ...") sonra da ``ok`` yollar; okunmazsa cevaplar bir kayar.
    ok_after_error = False

    def __init__(self, port: str, baud: int = 115200, timeout: float = 2.0):
        import serial

        self._init_sync()
        # Kısa okuma dilimi: E-stop, cevap bekleyen thread'i en geç bu sürede uyandırır.
        # ``socket://adres:port``: Klipper kartının /tmp/printer ucuna ağdan bağlantı.
        opener = serial.serial_for_url if "://" in port else serial.Serial
        self.ser: SerialLike = opener(port, baud, timeout=min(timeout, 0.25))
        # P2-A4: bloklayan ``time.sleep(2)`` event loop'u 2 sn dondurur. Sync
        # constructor hâlâ var (backward-compat) ama yeni kod ``open()`` async
        # factory kullanmalı — orada ``asyncio.to_thread`` + ``await asyncio.sleep``.
        time.sleep(2)
        self._drain()

    @classmethod
    async def open(cls, port: str, baud: int = 115200, timeout: float = 2.0) -> "GcodeDriver":
        """Async factory: serial open + 2 sn bekleme'yi thread'e taşır (P2-A4).

        ``__init__`` sync olduğu için event loop'u bloklar; bu factory
        constructor'ı (2 sn boot beklemesi dahil) thread'de çalıştırır.
        """
        return await asyncio.to_thread(cls, port, baud, timeout)

    @classmethod
    def from_serial(cls, ser: SerialLike) -> GcodeDriver:
        inst = cls.__new__(cls)
        inst._init_sync()
        inst.ser = ser
        return inst

    def _init_sync(self) -> None:
        self._lock = threading.Lock()  # tek komut–cevap çifti
        self._write_lock = threading.Lock()  # yalnızca write(); E-stop bunu bekler
        self._halted = threading.Event()

    @property
    def halted(self) -> bool:
        return self._halted.is_set()

    def emergency(self, *cmds: str) -> None:
        """Sıra ve ``ok`` beklemeden yaz; bekleyen ``send()`` MotionHalted ile döner."""
        self._halted.set()
        with self._write_lock:
            for cmd in cmds:
                self.ser.write(f"{cmd}\n".encode())

    def clear_halt(self) -> None:
        """E-stop kilidini aç; sahipsiz kalan ``ok`` satırlarını at."""
        if not self._halted.is_set():
            return
        with self._lock:
            self._drain()
            self._halted.clear()

    def close(self) -> None:
        if hasattr(self.ser, "close"):
            self.ser.close()

    def _drain(self) -> None:
        if hasattr(self.ser, "reset_input_buffer"):
            self.ser.reset_input_buffer()

    def send(self, cmd: str) -> list[str]:
        line = cmd.strip()
        if not line:
            return []
        with self._lock:
            return self._send_locked(line)

    def _send_locked(self, line: str) -> list[str]:
        # Komut başına deadline; her readline() seri timeout'a düşer ama sonsuz
        # döngüye karşı ek koruma sağlar (kart hiç yanıt vermezse burada yakalar).
        deadline = time.monotonic() + self._send_timeout()
        with self._write_lock:
            # Kontrol kilidin içinde: E-stop'tan sonra araya hareket komutu giremez.
            if self._halted.is_set():
                raise MotionHalted(f"E-stop etkin; {line!r} gönderilmedi")
            self.ser.write(f"{line}\n".encode())
        responses: list[str] = []
        error: str | None = None
        pending = b""
        while True:
            if self._halted.is_set():
                raise MotionHalted(f"E-stop: {line!r} yarıda kesildi")
            if time.monotonic() > deadline:
                raise MarlinError(
                    f"timeout: no 'ok' within {self._send_timeout():.1f}s for {line!r}"
                )
            raw = self.ser.readline()
            if not raw:
                continue
            # Kısa zaman aşımı satırı ortadan bölebilir; satır sonu gelene dek biriktir.
            pending += raw
            if not pending.endswith(b"\n"):
                continue
            text = pending.decode(errors="replace").strip()
            pending = b""
            if not text:
                continue
            if self._halted.is_set():
                # Bu ``ok`` E-stop komutlarına ait olabilir; hareketi bitmiş sayma.
                raise MotionHalted(f"E-stop: {line!r} yarıda kesildi")
            responses.append(text)
            low = text.lower()
            if self.ok_after_error:
                if text.startswith("!!"):
                    error = text
                elif low == "ok" or low.startswith("ok "):
                    if error is not None:
                        raise MarlinError(error)
                    return responses
                continue
            if re.search(r"(?:^|\s)ok(?:\s|$)", low):
                return responses
            # P2-A4: precise error regex (error/!!/resend:) — comment'lerde
            # "error" geçen komutlar artık false-positive yapmaz.
            if _ERR_RE.search(low):
                raise MarlinError(text)
            if "busy" in low or "processing" in low:
                # P2-A4: busy/processing geldiğinde deadline'ı resetle —
                # kart ilerliyor ama uzun süren işlerde timeout'a düşmesin.
                deadline = time.monotonic() + self._send_timeout()
                continue

    def _send_timeout(self) -> float:
        # Lazy import: settings modülü gcode_driver'a bağımlı, döngüsel import'tan kaçın.
        try:
            from app.config.settings import settings as _s  # type: ignore
            return float(getattr(_s, "serial_timeout_s", 10.0))
        except Exception:
            return 10.0

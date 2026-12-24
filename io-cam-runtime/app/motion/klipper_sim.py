"""Klipper zamanlamasını gerçek zamanda taklit eden seri port (test ve mock mod).

Taklit edilen kurallar (klippy/toolhead.py): kuyruk boşaldıktan sonra hareket en erken
``şimdi + 0,25 s``'de başlar, 1 s'den dolu kuyrukta ``ok`` gecikir, SET_SERVO / SET_PIN bir
önceki hareketin sonunda uygulanır, aynı doğru üzerindeki parçalar yavaşlamadan birleşir.
Motor kaçırması, kayış esnemesi ve titreşim taklit edilmez.
"""
from __future__ import annotations

import math
import time
from bisect import bisect_right

from app.config.settings import settings
from app.motion.z_servo import needle_height, tip_height

BUFFER_START = 0.25
BUFFER_HIGH = 1.0


class KlipperSim:
    def __init__(self) -> None:
        self.t0 = time.monotonic()
        self.written: list[str] = []
        self.shutdown = False
        self.print_time = 0.0
        self.prime = True
        self.stalls = 0  # kuyruk boşaldığı için eklenen duraklama sayısı
        self.stall_s = 0.0
        self.pos = {"X": 0.0, "Y": 0.0, "A": 0.0}
        self.vel, self.acc = 100.0, 1000.0
        self.grip = True  # vakum anahtarı
        self.confirm = False  # onay butonu basılı mı
        self._group: list[tuple[dict, dict]] = []
        self._callbacks: list[tuple[float, object]] = []
        self.moves: list[tuple[float, float, dict, dict, float]] = []  # t0, süre, baş, son, hız
        self.servo: list[tuple[float, float]] = [(0.0, 0.0)]  # (an, hedef krank açısı)
        self.needle: list[tuple[float, float]] = [(0.0, 0.0)]
        self.pins: list[tuple[float, str, float]] = []
        self._out: list[tuple[float, bytes]] = []

    def now(self) -> float:
        return time.monotonic() - self.t0

    # ── Hareket kuyruğu ───────────────────────────────────────────────
    def _calc_print_time(self) -> None:
        floor = self.now() + BUFFER_START
        if floor > self.print_time:
            if self.print_time > 0:
                self.stalls += 1
                self.stall_s += floor - self.print_time
            self.print_time = floor

    def _flush(self) -> None:
        if self._group:
            if self.prime:
                self._calc_print_time()
                self.prime = False
            start, end = self._group[0][0], self._group[-1][1]
            dist = math.hypot(end["X"] - start["X"], end["Y"] - start["Y"])
            turn = abs(end["A"] - start["A"])
            v, a, path = self.vel, self.acc, dist
            if dist < 1e-6:
                v, a, path = settings.kl_rot_velocity, settings.kl_rot_accel, turn
            elif turn > 0:
                v = min(v, settings.kl_rot_velocity * dist / turn)
                a = min(a, settings.kl_rot_accel * dist / turn)
            vp = min(v, math.sqrt(a * path)) if path > 0 else v
            total = path / vp + vp / a if path > 0 else 0.0
            self.moves.append((self.print_time, total, dict(start), dict(end), vp))
            for left, fn in self._callbacks:
                ramp = vp * vp / (2 * a)
                t_left = math.sqrt(2 * left / a) if left <= ramp else vp / a + (left - ramp) / vp
                fn(self.print_time + total - t_left)  # type: ignore[operator]
            self.print_time += total
        self._group, self._callbacks = [], []
        self.prime = True

    def _at_queue_end(self, fn) -> None:
        if self._group:
            self._callbacks.append((0.0, fn))
        else:
            fn(max(self.print_time, self.now()))

    def _dwell(self, s: float) -> None:
        self._flush()
        self._calc_print_time()
        self.print_time += s

    def _move(self, args: dict[str, float]) -> None:
        new = {**self.pos, **{k: args[k] for k in "XYA" if k in args}}
        if self._group:
            a, b = self._group[0][0], self.pos
            u = (b["X"] - a["X"], b["Y"] - a["Y"])
            w = (new["X"] - b["X"], new["Y"] - b["Y"])
            nu, nw = math.hypot(*u), math.hypot(*w)
            if nu < 1e-6 or nw < 1e-6 or (u[0] * w[0] + u[1] * w[1]) / (nu * nw) < 0.99999:
                self._flush()
                self.prime = False
            else:
                self._callbacks = [(left + nw, fn) for left, fn in self._callbacks]
        self._group.append((dict(self.pos), new))
        self.pos = new

    # ── Kayıttan okuma (testler) ──────────────────────────────────────
    def crank_at(self, t: float, servo: list[tuple[float, float]] | None = None) -> float:
        servo = servo or self.servo
        deg, k = 0.0, bisect_right([s[0] for s in servo], t)
        for i in range(k):
            start, target = servo[i]
            end = servo[i + 1][0] if i + 1 < k else t
            step = max(0.0, end - start - settings.kl_servo_lag_s) * settings.kl_servo_deg_s
            deg += max(-step, min(step, target - deg))
        return deg

    def tip_at(self, t: float) -> float:
        return tip_height(self.crank_at(t))

    def needle_at(self, t: float) -> float:
        return needle_height(self.crank_at(t, self.needle))

    def xy_at(self, move: tuple, t: float) -> tuple[float, float]:
        t0, total, a, b, vp = move
        dist = math.hypot(b["X"] - a["X"], b["Y"] - a["Y"])
        if dist < 1e-6:
            return b["X"], b["Y"]
        ramp = total - dist / vp
        s = t - t0
        if s < ramp:
            d = vp * s * s / (2 * ramp)
        elif s > total - ramp:
            d = dist - vp * (total - s) ** 2 / (2 * ramp)
        else:
            d = vp * (s - ramp / 2)
        f = d / dist
        return a["X"] + (b["X"] - a["X"]) * f, a["Y"] + (b["Y"] - a["Y"]) * f

    # ── Seri port arayüzü ─────────────────────────────────────────────
    def write(self, data: bytes) -> int:
        for line in data.decode().splitlines():
            if line.strip():
                self.written.append(line.strip())
                self._run(line.strip())
        return len(data)

    def _reply(self, *lines: str) -> None:
        # Dolu kuyruk: Klipper komutu ancak kuyruk 1 s'nin altına inince onaylar.
        at = time.monotonic() + max(0.0, self.print_time - self.now() - BUFFER_HIGH)
        for text in (*lines, "ok"):
            self._out.append((at, text.encode() + b"\n"))

    def _run(self, line: str) -> None:
        words = line.split()
        cmd = words[0].upper()
        if cmd == "M112":
            self.shutdown = True
            return
        if cmd == "FIRMWARE_RESTART":
            self.shutdown = False
            self._group, self._callbacks, self.prime = [], [], True
            return self._reply()
        if self.shutdown:
            return self._reply("!! Printer is shutdown")
        kv = dict(w.split("=", 1) for w in words[1:] if "=" in w)
        if cmd in ("G0", "G1"):
            self._move({w[0].upper(): float(w[1:]) for w in words[1:]})
        elif cmd == "G4":
            self._dwell(float(words[1][1:]) / 1000)
        elif cmd == "SET_SERVO":
            needle = kv["SERVO"] == "igne_servo"
            top, sign = (
                (settings.kl_needle_top_deg, settings.kl_needle_dir) if needle
                else (settings.kl_servo_top_deg, settings.kl_servo_dir)
            )
            log, deg = self.needle if needle else self.servo, (float(kv["ANGLE"]) - top) / sign
            self._at_queue_end(lambda t: log.append((t, deg)))
        elif cmd == "SET_PIN":
            self._at_queue_end(lambda t: self.pins.append((t, kv["PIN"], float(kv["VALUE"]))))
        elif cmd == "SET_VELOCITY_LIMIT":
            self.vel, self.acc = float(kv["VELOCITY"]), float(kv["ACCEL"])
        elif cmd == "MANUAL_STEPPER":
            self._flush()
            if "SET_POSITION" in kv and "MOVE" not in kv:
                self.pos["A"] = 0.0
        elif cmd == "G28":
            self._dwell(0.1)
            self.pos.update(X=-12.0, Y=81.0)
        elif cmd == "IO_TIME":
            return self._reply(f"// io_time {self.print_time:.4f} {self.now():.4f}")
        elif cmd == "M400":
            self._flush()
            self._out.append((time.monotonic() + max(0.0, self.print_time - self.now()), b"ok\n"))
            return
        elif cmd == "QUERY_BUTTON":
            on = self.confirm if kv["BUTTON"] == "onay" else self.grip
            return self._reply(f"// {kv['BUTTON']}: {'PRESSED' if on else 'RELEASED'}")
        elif cmd not in ("G21", "G90"):
            return self._reply(f'!! Unknown command:"{cmd}"')
        self._reply()

    def readline(self) -> bytes:
        if not self._out:
            time.sleep(0.002)
            return b""
        at, text = self._out[0]
        wait = at - time.monotonic()
        if wait > 0:
            time.sleep(min(wait, 0.05))
            if at > time.monotonic():
                return b""
        self._out.pop(0)
        return text

    def reset_input_buffer(self) -> None:
        self._out.clear()

    def close(self) -> None: ...

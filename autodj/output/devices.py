"""Multi-speaker output: one mix, played on 2-3 audio devices at once.

Software only: each paired Bluetooth speaker is its own Windows (WASAPI)
endpoint, and we open them all simultaneously. Bluetooth speakers differ in
latency (often 150-300 ms) and their clocks drift, so each device gets:
  * delay_ms   - fixed alignment, measured with `calibrate` (mic + chirp)
  * trim_db    - manual level match
  * drift correction - each device's buffer fill is watched and its feed
                 is resampled by a tiny factor (+/-0.5% max) to keep it
                 locked to the master clock.

Bandwidth reality (built-in radio): 2 speakers is the safe target, 3 is the
edge; 2.4 GHz Wi-Fi on the same radio makes dropouts likelier. Use
`capacity_test` to add speakers one at a time and watch for underruns.
"""
from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass, field
from typing import Iterable

import numpy as np

SR = 44100


def _sd():
    try:
        import sounddevice as sd
    except OSError as e:
        raise RuntimeError("Audio output needs PortAudio: pip install sounddevice") from e
    return sd


@dataclass
class DeviceConfig:
    device: int | str               # sounddevice index or name substring
    delay_ms: float = 0.0
    trim_db: float = 0.0
    name: str = ""


@dataclass
class DriftTracker:
    """PI controller on buffer fill level -> resample ratio."""
    target: int
    kp: float = 2e-7
    ki: float = 2e-10
    limit: float = 0.005
    _integral: float = 0.0
    ratio: float = 1.0

    def update(self, fill: int) -> float:
        err = fill - self.target                       # positive: device consumes too slowly
        self._integral = float(np.clip(self._integral + err, -1e7, 1e7))
        adj = self.kp * err + self.ki * self._integral
        self.ratio = float(np.clip(1.0 + adj, 1 - self.limit, 1 + self.limit))
        return self.ratio


class _Fifo:
    """Thread-safe sample FIFO feeding one device callback."""

    def __init__(self, channels: int = 2):
        self._buf = np.zeros((0, channels), np.float32)
        self._lock = threading.Lock()
        self.underruns = 0

    def push(self, x: np.ndarray) -> None:
        with self._lock:
            self._buf = np.concatenate([self._buf, x])

    def pull(self, n: int) -> np.ndarray:
        with self._lock:
            out = self._buf[:n]
            self._buf = self._buf[n:]
        if len(out) < n:
            self.underruns += 1
            out = np.concatenate([out, np.zeros((n - len(out), out.shape[1]), np.float32)])
        return out

    def __len__(self) -> int:
        return len(self._buf)


def _resample_block(x: np.ndarray, ratio: float, state: dict) -> np.ndarray:
    """Stretch a block by `ratio` (>1 = more samples) with linear interpolation.

    Phase-continuous across blocks: `state` carries the previous block's last
    sample and the fractional read position.
    """
    prev = state.get("last")
    xx = x if prev is None else np.concatenate([prev[None, :], x])
    pos0 = state.get("pos", 0.0)                     # read position in xx coordinates
    step = 1.0 / ratio
    n_out = max(0, int(np.floor((len(xx) - 1 - pos0) / step)) + 1) if len(xx) > 1 else 0
    pos = pos0 + step * np.arange(n_out)
    idx = np.arange(len(xx))
    out = np.stack([np.interp(pos, idx, xx[:, c]) for c in range(xx.shape[1])], 1).astype(np.float32)
    nxt = pos0 + step * n_out
    state["pos"] = nxt - (len(xx) - 1)               # relative to last sample, which becomes index 0
    state["last"] = xx[-1]
    return out


class SpeakerOutput:
    """One device's stream + FIFO + drift correction."""

    def __init__(self, cfg: DeviceConfig, sr: int = SR, latency: str = "high"):
        self.cfg = cfg
        self.sr = sr
        self.fifo = _Fifo()
        self.gain = 10 ** (cfg.trim_db / 20)
        self.target_fill = int(0.25 * sr)               # 250 ms cushion for Bluetooth
        self.drift = DriftTracker(self.target_fill)
        self._rs_state: dict = {}
        self._latency = latency
        self.stream = None
        self.fifo.push(np.zeros((int(cfg.delay_ms / 1000 * sr), 2), np.float32))

    def start(self):
        sd = _sd()

        def cb(outdata, frames, _time, status):
            outdata[:] = self.fifo.pull(frames)[:, :outdata.shape[1]] * self.gain

        self.stream = sd.OutputStream(device=self.cfg.device, samplerate=self.sr, channels=2,
                                      dtype="float32", latency=self._latency, callback=cb)
        self.stream.start()

    def feed(self, block: np.ndarray):
        ratio = self.drift.update(len(self.fifo) - int(self.cfg.delay_ms / 1000 * self.sr))
        # fifo too full -> device slow -> feed fewer samples (ratio<1)
        self.fifo.push(_resample_block(block, 2 - ratio, self._rs_state))

    def stop(self):
        if self.stream is not None:
            self.stream.stop()
            self.stream.close()


class MultiDeviceOutput:
    def __init__(self, devices: list[DeviceConfig], sr: int = SR):
        if not devices:
            raise ValueError("Need at least one output device")
        self.speakers = [SpeakerOutput(d, sr) for d in devices]
        self.sr = sr

    def play(self, blocks: Iterable[np.ndarray], stop: threading.Event | None = None):
        for s in self.speakers:
            s.start()
        try:
            t0 = time.monotonic()
            played = 0
            for b in blocks:
                if stop is not None and stop.is_set():
                    break
                for s in self.speakers:
                    s.feed(b)
                played += len(b)
                # pace the producer against the wall clock, keep ~0.5 s ahead
                ahead = played / self.sr - (time.monotonic() - t0)
                if ahead > 0.5:
                    time.sleep(ahead - 0.5)
            time.sleep(1.0)
        finally:
            for s in self.speakers:
                s.stop()

    def stats(self) -> list[dict]:
        return [{"device": s.cfg.name or s.cfg.device, "underruns": s.fifo.underruns,
                 "drift_ratio": round(s.drift.ratio, 6)} for s in self.speakers]


# ----------------------------------------------------------------- utilities
def list_output_devices() -> list[dict]:
    sd = _sd()
    out = []
    apis = sd.query_hostapis()
    for i, d in enumerate(sd.query_devices()):
        if d["max_output_channels"] > 0:
            out.append({"index": i, "name": d["name"], "hostapi": apis[d["hostapi"]]["name"],
                        "bluetooth_guess": any(k in d["name"].lower()
                                               for k in ("bluetooth", "bt ", "a2dp", "hands-free",
                                                         "headphones", "speaker ("))})
    return out


def chirp(sr: int = SR, dur: float = 0.5, f0: float = 300, f1: float = 6000) -> np.ndarray:
    t = np.arange(int(sr * dur)) / sr
    k = (f1 - f0) / dur
    y = np.sin(2 * np.pi * (f0 * t + 0.5 * k * t * t)) * np.hanning(len(t))
    return (0.5 * y).astype(np.float32)


def estimate_delay(reference: np.ndarray, recording: np.ndarray, sr: int = SR) -> float:
    """Delay (ms) of `reference` inside `recording`, via FFT cross-correlation."""
    n = len(reference) + len(recording)
    nfft = 1 << (n - 1).bit_length()
    R = np.fft.rfft(recording, nfft) * np.conj(np.fft.rfft(reference, nfft))
    R /= np.abs(R) + 1e-12                              # PHAT weighting: robust in rooms
    cc = np.fft.irfft(R, nfft)[: len(recording)]
    return float(np.argmax(cc) / sr * 1000)


def calibrate(devices: list[DeviceConfig], mic: int | str | None = None, sr: int = SR) -> list[float]:
    """Play a chirp on each device in turn, record with the mic, return relative delays (ms).

    Apply as delay_ms = max(measured) - measured[i], so every speaker lands together.
    """
    sd = _sd()
    ref = chirp(sr)
    sig = np.concatenate([np.zeros(int(0.2 * sr), np.float32), ref, np.zeros(int(1.0 * sr), np.float32)])
    measured = []
    for d in devices:
        rec = sd.playrec(np.stack([sig, sig], 1), samplerate=sr, channels=1,
                         device=(mic, d.device), blocking=True)[:, 0]
        measured.append(estimate_delay(ref, rec, sr) - 200.0)
    m = max(measured)
    return [round(m - x, 1) for x in measured]


def capacity_test(devices: list[DeviceConfig], seconds: float = 20.0, sr: int = SR) -> list[dict]:
    """Add speakers one at a time, playing a quiet tone, and report underruns at each step."""
    results = []
    tone = (0.05 * np.sin(2 * np.pi * 440 * np.arange(4096) / sr)).astype(np.float32)
    blk = np.stack([tone, tone], 1)
    for k in range(1, len(devices) + 1):
        out = MultiDeviceOutput(devices[:k], sr)
        n_blocks = int(seconds * sr / len(blk))
        out.play(blk for _ in range(n_blocks))
        st = out.stats()
        results.append({"speakers": k, "ok": all(s["underruns"] <= 2 for s in st), "detail": st})
        if not results[-1]["ok"]:
            break
    return results


WIFI_WARNING = ("Tip: your PC's Bluetooth shares its radio with 2.4 GHz Wi-Fi. If speakers "
                "stutter, switch Wi-Fi to 5 GHz or Ethernet, and keep speakers within ~5 m.")

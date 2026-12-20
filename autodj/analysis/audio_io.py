"""Decoding and resampling helpers."""
from __future__ import annotations

from math import gcd

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly


def resample(x: np.ndarray, sr_in: int, sr_out: int) -> np.ndarray:
    if sr_in == sr_out:
        return x
    g = gcd(sr_in, sr_out)
    return resample_poly(x, sr_out // g, sr_in // g, axis=0).astype(np.float32)


def load_audio(path: str, sr: int = 44100, mono: bool = False) -> np.ndarray:
    """Return float32 audio shaped (n,) if mono else (n, 2), resampled to `sr`."""
    data, file_sr = sf.read(path, dtype="float32", always_2d=True)
    if mono:
        data = data.mean(axis=1, keepdims=True)
    elif data.shape[1] == 1:
        data = np.repeat(data, 2, axis=1)
    elif data.shape[1] > 2:
        data = data[:, :2]
    data = resample(data, file_sr, sr)
    return data[:, 0] if mono else data

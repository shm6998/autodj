"""Synthetic house-style test tracks: four-on-the-floor kick, offbeat hats, a chord."""
import numpy as np
import soundfile as sf

PITCH = {"C": 0, "C#": 1, "D": 2, "D#": 3, "E": 4, "F": 5, "F#": 6, "G": 7, "G#": 8, "A": 9, "A#": 10, "B": 11}


def make_track(bpm=124.0, key="A minor", seconds=60.0, sr=22050, energy=0.7, intro=0.0, seed=0):
    rng = np.random.default_rng(seed)
    n = int(seconds * sr)
    y = np.zeros(n, np.float32)
    period = 60.0 / bpm
    kick_len = int(0.15 * sr)
    tk = np.arange(kick_len) / sr
    kick = np.sin(2 * np.pi * (50 + 100 * np.exp(-tk * 30)) * tk) * np.exp(-tk * 18)
    hat = rng.standard_normal(int(0.03 * sr)) * np.exp(-np.arange(int(0.03 * sr)) / (0.005 * sr))
    t = intro
    while t < seconds - 0.2:
        i = int(t * sr)
        y[i:i + kick_len] += 0.9 * kick[: n - i]
        j = int((t + period / 2) * sr)
        if j < n - len(hat):
            y[j:j + len(hat)] += 0.15 * energy * hat
        t += period
    tonic, mode = key.split()
    root = PITCH[tonic]
    third = 3 if mode == "minor" else 4
    tt = np.arange(n) / sr
    pad = np.zeros(n)
    for semis, amp in ((0, 1.0), (third, 0.7), (7, 0.8), (12, 0.4)):
        f = 220.0 * 2 ** ((root - 9 + semis) / 12)
        pad += amp * np.sin(2 * np.pi * f * tt)
    pad *= (tt >= intro)
    y += (0.12 + 0.12 * energy) * pad.astype(np.float32)
    y *= 0.3 + 0.7 * energy
    return (y / max(1.0, np.abs(y).max() * 1.05)).astype(np.float32), sr


def write_track(path, **kw):
    y, sr = make_track(**kw)
    sf.write(path, y, sr)
    return path

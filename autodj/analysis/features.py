"""Track analysis: tempo, beat grid, musical key, and energy.

Pure numpy/scipy so it runs anywhere. The algorithms are deliberately
classic and inspectable:
  * tempo   - spectral-flux onset envelope -> autocorrelation with a
              log-normal tempo prior (centred on 120 BPM), then octave
              correction into the 70-180 BPM DJ range.
  * beats   - phase that maximises onset energy on the beat grid.
  * key     - chroma vector correlated with Krumhansl-Kessler profiles
              for all 24 keys, mapped to the Camelot wheel.
  * energy  - loudness, onset density and brightness, combined to 0..1.
"""
from __future__ import annotations

import numpy as np
from scipy.signal import stft

from ..models import TrackFeatures
from ..sequencer.camelot import key_to_camelot

ANALYSIS_SR = 22050
N_FFT = 2048
HOP = 512
BPM_MIN, BPM_MAX = 70.0, 180.0

PITCHES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
# Krumhansl-Kessler key profiles
MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])


def _spectrogram(y: np.ndarray, sr: int):
    f, _, Z = stft(y, fs=sr, nperseg=N_FFT, noverlap=N_FFT - HOP, boundary=None, padded=False)
    return f, np.abs(Z).astype(np.float32)


def onset_envelope(S: np.ndarray) -> np.ndarray:
    logS = np.log1p(100.0 * S)
    flux = np.maximum(0.0, np.diff(logS, axis=1)).sum(axis=0)
    flux = np.concatenate([[0.0], flux])
    # remove slow trend so loud sections don't dominate
    k = 16
    if len(flux) > 2 * k:
        trend = np.convolve(flux, np.ones(2 * k + 1) / (2 * k + 1), mode="same")
        flux = np.maximum(0.0, flux - trend)
    g = np.exp(-0.5 * (np.arange(-3, 4) / 1.2) ** 2)
    flux = np.convolve(flux, g / g.sum(), mode="same")
    m = flux.max()
    return flux / m if m > 0 else flux


def estimate_tempo(env: np.ndarray, frame_rate: float, prior_bpm: float = 122.0,
                   prior_width: float = 0.8) -> float:
    if len(env) < 8 or not env.any():
        return 120.0
    e = env - env.mean()
    n = len(e)
    spec = np.fft.rfft(e, 2 * n)
    ac = np.fft.irfft(spec * np.conj(spec))[:n]
    ac /= ac[0] if ac[0] > 0 else 1.0
    # evaluate on a fine BPM grid with fractional lags (integer lags bias tempo)
    bpms = np.arange(50.0, 240.0, 0.25)
    lags = 60.0 * frame_rate / bpms
    idx = np.arange(n)
    support = np.zeros(len(bpms))
    # comb: a true beat period also shows peaks at 2x, 3x, 4x its lag
    for k, w in ((1, 1.0), (2, 0.6), (3, 0.4), (4, 0.3)):
        kl = lags * k
        ok = kl < n - 1
        support[ok] += w * np.interp(kl[ok], idx, ac)
    support = np.maximum(support, 0)
    prior = np.exp(-0.5 * (np.log2(bpms / prior_bpm) / prior_width) ** 2)
    score = support * prior
    lag = float(lags[int(np.argmax(score))])
    bpm = 60.0 * frame_rate / lag
    while bpm < BPM_MIN:
        bpm *= 2
    while bpm > BPM_MAX:
        bpm /= 2
    return float(bpm)


def refine_tempo(env: np.ndarray, frame_rate: float, bpm: float) -> tuple[float, float]:
    """Fine-search tempo and phase jointly over a comb of beat positions."""
    best = (-1.0, bpm, 0.0)
    t = np.arange(len(env)) / frame_rate
    for cand in np.linspace(bpm * 0.985, bpm * 1.015, 31):
        period = 60.0 / cand
        phases = np.linspace(0, period, 48, endpoint=False)
        for ph in phases:
            beats = np.arange(ph, t[-1], period)
            idx = np.clip(np.round(beats * frame_rate).astype(int), 0, len(env) - 1)
            s = env[idx].mean()
            if s > best[0]:
                best = (s, cand, ph)
    return float(best[1]), float(best[2])


def estimate_key(S: np.ndarray, freqs: np.ndarray) -> tuple[str, float]:
    valid = (freqs > 55.0) & (freqs < 2000.0)
    f = freqs[valid]
    midi = 69 + 12 * np.log2(f / 440.0)
    pc = np.round(midi).astype(int) % 12
    energy = (S[valid] ** 2).sum(axis=1)
    chroma = np.bincount(pc, weights=energy, minlength=12)
    if chroma.sum() <= 0:
        return "C major", 0.0
    chroma = chroma / chroma.sum()
    scores = []
    for mode, prof in (("major", MAJOR), ("minor", MINOR)):
        for root in range(12):
            p = np.roll(prof, root)
            scores.append((float(np.corrcoef(chroma, p)[0, 1]), f"{PITCHES[root]} {mode}"))
    scores.sort(reverse=True)
    best, second = scores[0][0], scores[1][0]
    conf = float(np.clip((best - second) * 5 + max(best, 0) * 0.5, 0, 1))
    return scores[0][1], conf


def estimate_energy(y: np.ndarray, S: np.ndarray, freqs: np.ndarray, env: np.ndarray) -> float:
    rms = float(np.sqrt(np.mean(y ** 2)) + 1e-9)
    loud = np.clip((20 * np.log10(rms) + 30) / 24, 0, 1)        # -30 dBFS..-6 dBFS
    density = np.clip(float((env > 0.3).mean()) * 4, 0, 1)
    mag = S.sum(axis=0) + 1e-9
    centroid = float(np.median((freqs[:, None] * S).sum(axis=0) / mag))
    bright = np.clip((centroid - 500) / 3000, 0, 1)
    return float(round(0.5 * loud + 0.3 * density + 0.2 * bright, 3))


def content_bounds(y: np.ndarray, sr: int, thresh_db: float = -45.0) -> tuple[float, float]:
    win = int(sr * 0.05)
    n = len(y) // win
    if n == 0:
        return 0.0, len(y) / sr
    frames = y[: n * win].reshape(n, win)
    db = 20 * np.log10(np.sqrt((frames ** 2).mean(axis=1)) + 1e-9)
    loud = np.nonzero(db > thresh_db)[0]
    if len(loud) == 0:
        return 0.0, len(y) / sr
    return loud[0] * win / sr, (loud[-1] + 1) * win / sr


def analyze_signal(y: np.ndarray, sr: int = ANALYSIS_SR) -> TrackFeatures:
    y = np.asarray(y, dtype=np.float32)
    if y.ndim == 2:
        y = y.mean(axis=1)
    duration = len(y) / sr
    freqs, S = _spectrogram(y, sr)
    env = onset_envelope(S)
    frame_rate = sr / HOP
    # time of frame i is (i * HOP) / sr, centred on the window; correct by half a window
    bpm0 = estimate_tempo(env, frame_rate)
    # beat phase from the low band: in house/party music the kick defines the grid,
    # and broadband offbeat hi-hats would otherwise pull the phase half a beat off
    low = freqs < 180.0
    env_low = onset_envelope(S[low]) if low.sum() > 2 else env
    bpm, phase = refine_tempo(0.3 * env + env_low, frame_rate, bpm0)
    phase = (phase + (N_FFT / 2) / sr) % (60.0 / bpm)
    key, conf = estimate_key(S, freqs)
    energy = estimate_energy(y, S, freqs, env)
    start, end = content_bounds(y, sr)
    period = 60.0 / bpm
    first_beat = phase + np.ceil(max(0.0, start - phase) / period) * period
    last_beat = phase + np.floor(max(0.0, end - phase) / period) * period
    return TrackFeatures(bpm=round(bpm, 2), beat_offset=round(phase, 4), key=key,
                         camelot=key_to_camelot(key), key_confidence=round(conf, 3),
                         energy=energy, duration=round(duration, 3),
                         first_beat=round(float(first_beat), 4),
                         last_beat=round(float(last_beat), 4))


def analyze_file(path: str) -> TrackFeatures:
    from .audio_io import load_audio
    return analyze_signal(load_audio(path, sr=ANALYSIS_SR, mono=True), ANALYSIS_SR)

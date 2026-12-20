"""Renders a SetPlan into one continuous, beat-matched stereo stream.

For each transition A -> B:
  1. Pick A's mix-out point: the latest 8-bar phrase boundary that leaves
     room for the overlap (or the first one after `max_play` seconds, so
     party sets keep moving).
  2. Ramp A's playback rate over `ramp_beats` so its tempo lands on B's
     native tempo, then hold it there through the overlap. B always plays
     at its own tempo, so nothing jumps after the mix.
  3. Align B's first beat with A's beat at the start of the overlap.
  4. Crossfade with a bass swap: B's lows stay cut for the first half of
     the overlap and A's lows are cut for the second half, so two kick
     drums never fight.
  If the tempos are too far apart to beat-match, do a short fade instead.

Rate changes use linear-interpolation resampling (pitch moves with tempo,
like a turntable). Key-lock time-stretching is a later upgrade.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator

import numpy as np
from scipy.signal import butter, sosfilt

from ..analysis.audio_io import load_audio
from ..models import Track
from ..sequencer.planner import SetPlan, tempo_relation

SR = 44100


@dataclass
class MixConfig:
    overlap_beats: int = 32            # 8 bars
    ramp_beats: int = 16
    phrase_beats: int = 32
    max_play: float | None = None      # seconds of each track before mixing out
    fallback_fade: float = 4.0         # seconds, for non-beatmatchable transitions
    bass_cutoff: float = 180.0
    block: int = 4096


@dataclass
class Segment:
    """A track's processed audio placed on the output timeline."""
    track: Track
    start: int                         # output sample where this audio begins
    audio: np.ndarray                  # (n, 2) float32, gains/EQ applied


def _vari_rate(x: np.ndarray, src_start: float, rates: np.ndarray) -> np.ndarray:
    """Read x from src_start (samples) advancing by rates[i] per output sample."""
    pos = src_start + np.concatenate([[0.0], np.cumsum(rates[:-1])])
    pos = np.clip(pos, 0, len(x) - 1)
    idx = np.arange(len(x))
    return np.stack([np.interp(pos, idx, x[:, c]) for c in range(x.shape[1])], axis=1).astype(np.float32)


class MixEngine:
    def __init__(self, config: MixConfig | None = None, loader=None):
        self.cfg = config or MixConfig()
        self.loader = loader or (lambda t: load_audio(t.path, sr=SR))
        self._lp = butter(4, self.cfg.bass_cutoff, btype="low", fs=SR, output="sos")

    # ---------------------------------------------------------------- helpers
    def _split(self, x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        low = sosfilt(self._lp, x, axis=0).astype(np.float32)
        return low, x - low

    def _mix_out_beat(self, track: Track, min_beat: float) -> float:
        """Source time (s) of the beat where the overlap starts."""
        f = track.features
        p = f.beat_period()
        need = (self.cfg.overlap_beats + 2) * p
        latest = f.last_beat - need
        n_phr = self.cfg.phrase_beats
        k_latest = np.floor((latest - f.first_beat) / (n_phr * p))
        if self.cfg.max_play:
            want = min_beat + self.cfg.max_play
            k = np.ceil((want - f.first_beat) / (n_phr * p))
            k = min(k, k_latest)
        else:
            k = k_latest
        t = f.first_beat + max(k, 0) * n_phr * p
        if t <= min_beat + self.cfg.ramp_beats * p:      # very short track: just go late
            t = max(min_beat + p, latest)
        return float(t)

    # ---------------------------------------------------------------- render
    def segments(self, plan: SetPlan) -> Iterator[Segment]:
        cfg = self.cfg
        tracks = plan.tracks
        out_pos = 0                                       # output sample where current track's audio starts
        cur_audio = self.loader(tracks[0])
        cur_src_start = 0.0                               # source seconds where current audio starts
        head_env = None                                   # (low_gain, high_gain) arrays for current head
        for i, a in enumerate(tracks):
            fa = a.features
            if i == len(tracks) - 1:
                body = cur_audio[int(cur_src_start * SR):]
                yield Segment(a, out_pos, self._apply_head(body, head_env))
                return
            b = tracks[i + 1]
            fb = b.features
            b_audio = self.loader(b)
            m, d = tempo_relation(fa.bpm, fb.bpm)
            matchable = abs(2 ** d - 1) <= 0.08
            pa = fa.beat_period()
            if matchable:
                # rate for A so that A's beats land on B's (possibly half/double) grid
                target_rate = (fb.bpm * m) / fa.bpm
                t_mix = self._mix_out_beat(a, cur_src_start)
                t_ramp = t_mix - cfg.ramp_beats * pa
                ramp_start = max(cur_src_start, t_ramp)
                n_plain = int(round((ramp_start - cur_src_start) * SR))
                plain = cur_audio[int(cur_src_start * SR): int(cur_src_start * SR) + n_plain]
                # ramp section: output length such that source advances (t_mix - ramp_start)
                src_ramp = (t_mix - ramp_start) * SR
                mean_rate = (1 + target_rate) / 2
                n_ramp = max(1, int(round(src_ramp / mean_rate)))
                rates_ramp = np.linspace(1.0, target_rate, n_ramp)
                ramp = _vari_rate(cur_audio, ramp_start * SR, rates_ramp)
                src_after_ramp = ramp_start * SR + rates_ramp.sum()
                # overlap: duration in output = overlap_beats of B's grid
                pb_out = 60.0 / (fb.bpm * m)
                n_ov = int(round(cfg.overlap_beats * pb_out * SR))
                ov_a = _vari_rate(cur_audio, src_after_ramp, np.full(n_ov, target_rate))
                # B starts at its first beat, aligned to the overlap start
                b_start = fb.first_beat
            else:
                t_mix = min(fa.last_beat, self._mix_out_beat(a, cur_src_start))
                n_plain = int(round((t_mix - cur_src_start) * SR))
                plain = cur_audio[int(cur_src_start * SR): int(cur_src_start * SR) + n_plain]
                ramp = np.zeros((0, 2), np.float32)
                n_ov = int(cfg.fallback_fade * SR)
                ov_a = cur_audio[int(t_mix * SR): int(t_mix * SR) + n_ov]
                n_ov = len(ov_a)
                b_start = fb.first_beat
            # A's fade-out envelopes over the overlap
            x = np.linspace(0, 1, n_ov, dtype=np.float32)
            if matchable:
                a_low = np.where(x < 0.5, 1.0, 0.0).astype(np.float32)
                a_high = np.clip(1.5 - 1.5 * x, 0, 1)          # stays up, then fades
                b_low = np.where(x < 0.5, 0.0, 1.0).astype(np.float32)
                b_high = np.clip(1.5 * x, 0, 1)
                # smooth the bass swap over ~1 beat to avoid clicks
                k = max(1, int(pb_out * SR))
                ker = np.ones(k, np.float32) / k
                a_low = np.convolve(a_low, ker, mode="same")
                b_low = np.convolve(b_low, ker, mode="same")
            else:
                a_low = a_high = np.cos(x * np.pi / 2)
                b_low = b_high = np.sin(x * np.pi / 2)
            lo, hi = self._split(ov_a)
            ov_a = lo * a_low[:, None] + hi * a_high[:, None]
            seg = np.concatenate([plain, ramp, ov_a]) if len(plain) or len(ramp) else ov_a
            yield Segment(a, out_pos, self._apply_head(seg, head_env))
            out_pos += len(plain) + len(ramp)
            cur_audio, cur_src_start = b_audio, b_start
            head_env = (b_low, b_high)

    def _apply_head(self, audio: np.ndarray, env) -> np.ndarray:
        if env is None:
            return audio
        lo_g, hi_g = env
        n = min(len(audio), len(lo_g))
        lo, hi = self._split(audio[:n])
        out = audio.copy()
        out[:n] = lo * lo_g[:n, None] + hi * hi_g[:n, None]
        return out

    def stream(self, plan: SetPlan, on_track=None) -> Iterator[np.ndarray]:
        """Yield fixed-size (block, 2) float32 blocks of the finished mix."""
        blk = self.cfg.block
        buf = np.zeros((0, 2), np.float32)
        buf_start = 0                                     # output sample index of buf[0]
        for seg in self.segments(plan):
            if on_track:
                on_track(seg.track, seg.start / SR)
            end = seg.start + len(seg.audio)
            need = end - buf_start
            if need > len(buf):
                buf = np.concatenate([buf, np.zeros((need - len(buf), 2), np.float32)])
            off = seg.start - buf_start
            buf[off: off + len(seg.audio)] += seg.audio
            # everything before seg.start + (overlap tail) is final once the next segment
            # begins; safe point = this segment's start (next one starts after it)
            safe = seg.start - buf_start
            while safe >= blk:
                yield np.clip(buf[:blk], -1, 1)
                buf = buf[blk:]
                buf_start += blk
                safe -= blk
        while len(buf):
            out = buf[:blk]
            if len(out) < blk:
                out = np.concatenate([out, np.zeros((blk - len(out), 2), np.float32)])
            yield np.clip(out, -1, 1)
            buf = buf[blk:]

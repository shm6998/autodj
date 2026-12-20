"""The 'DJ brain': orders a playlist into a set.

A set is scored as a sum of transition costs:
  * tempo    - % BPM change after allowing half/double-time mixes; anything
               beyond what can be beat-matched (default 8%) is heavily penalised.
  * harmony  - Camelot-wheel distance between keys (weighted by key confidence).
  * energy   - how far each track's relative energy sits from a target "arc"
               (warm-up -> build -> peak -> short cool-down).

We build a greedy set, then improve it with simulated-annealing style
2-opt / swap / move moves. Fast enough for playlists of a few hundred tracks.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

import numpy as np

from ..models import Track
from .camelot import harmonic_distance

ARCS = {
    # position in set (0..1) -> desired relative energy (0..1)
    "party": [(0.0, 0.35), (0.2, 0.55), (0.55, 0.8), (0.8, 1.0), (0.92, 0.95), (1.0, 0.7)],
    "chill": [(0.0, 0.3), (0.5, 0.5), (1.0, 0.3)],
    "peak": [(0.0, 0.6), (0.3, 0.85), (1.0, 1.0)],
    "flat": [(0.0, 0.5), (1.0, 0.5)],
}


@dataclass
class PlannerConfig:
    arc: str = "party"
    w_tempo: float = 1.0
    w_key: float = 0.6
    w_energy: float = 2.0
    w_vibe: float = 1.0
    max_stretch: float = 0.08          # max tempo change we will beat-match
    iterations: int = 4000
    bpm_range: tuple[float, float] | None = None   # e.g. (118, 132) for a tight house set
    seed: int = 7


@dataclass
class Transition:
    from_track: Track
    to_track: Track
    tempo_ratio: float                 # multiply incoming bpm by this to match outgoing grid
    tempo_change_pct: float
    harmonic: float
    beatmatchable: bool


@dataclass
class SetPlan:
    tracks: list[Track]
    transitions: list[Transition] = field(default_factory=list)
    cost: float = 0.0
    arc: str = "party"
    left_out: list[Track] = field(default_factory=list)

    def summary(self) -> str:
        lines = [f"Set plan ({len(self.tracks)} tracks, arc={self.arc}, cost={self.cost:.2f})"]
        if self.left_out:
            lines.append(f"Left out (outside BPM range): " + "; ".join(t.label for t in self.left_out))
        for i, t in enumerate(self.tracks):
            f = t.features
            lines.append(f"{i + 1:>3}. {t.label[:48]:<48} {f.bpm:6.1f} BPM  {f.camelot:>3}  "
                         f"energy {f.energy:.2f}")
            if i < len(self.transitions):
                tr = self.transitions[i]
                mark = "beat-match" if tr.beatmatchable else "quick cut/echo"
                lines.append(f"       -> {tr.tempo_change_pct:+.1f}% tempo, key dist "
                             f"{tr.harmonic:.1f}, {mark}")
        return "\n".join(lines)


def arc_value(arc: str, x: float) -> float:
    pts = ARCS[arc]
    xs, ys = zip(*pts)
    return float(np.interp(x, xs, ys))


def tempo_relation(bpm_from: float, bpm_to: float) -> tuple[float, float]:
    """Best multiplier (1, 2 or 0.5) and resulting signed log2 tempo change."""
    best = (1.0, math.inf)
    for m in (1.0, 2.0, 0.5):
        d = math.log2(bpm_from / (bpm_to * m))
        if abs(d) < abs(best[1]):
            best = (m, d)
    return best


def _energy_ranks(tracks: list[Track]) -> dict[str, float]:
    order = sorted(tracks, key=lambda t: t.features.energy)
    n = max(1, len(order) - 1)
    return {t.id: i / n for i, t in enumerate(order)}


class Planner:
    def __init__(self, config: PlannerConfig | None = None):
        self.cfg = config or PlannerConfig()

    def pair_cost(self, a: Track, b: Track) -> float:
        fa, fb = a.features, b.features
        _, d = tempo_relation(fa.bpm, fb.bpm)
        pct = abs(2 ** d - 1)
        tempo = (pct / 0.02) ** 2 * 0.25            # 2% => 0.25, 6% => 2.25
        if pct > self.cfg.max_stretch:
            tempo += 6.0
        conf = min(fa.key_confidence, fb.key_confidence)
        key = harmonic_distance(fa.camelot, fb.camelot) * (0.4 + 0.6 * conf)
        # vibe: mood (valence) and danceability jumps, when a provider supplied them
        vibe = 0.0
        for k in ("valence", "danceability"):
            if k in a.hints and k in b.hints:
                vibe += abs(float(a.hints[k]) - float(b.hints[k]))
        return self.cfg.w_tempo * tempo + self.cfg.w_key * key + self.cfg.w_vibe * vibe

    def set_cost(self, order: list[Track], ranks: dict[str, float], pair) -> float:
        n = len(order)
        c = 0.0
        for i, t in enumerate(order):
            x = i / (n - 1) if n > 1 else 0.0
            c += self.cfg.w_energy * abs(ranks[t.id] - arc_value(self.cfg.arc, x))
            if i:
                c += pair[(order[i - 1].id, t.id)]
        return c

    def plan(self, tracks: list[Track]) -> SetPlan:
        tracks = [t for t in tracks if t.features is not None]
        left_out = []
        if self.cfg.bpm_range:
            lo, hi = self.cfg.bpm_range

            def in_range(b):  # allow half/double-time
                return any(lo <= b * m <= hi for m in (1.0, 2.0, 0.5))
            left_out = [t for t in tracks if not in_range(t.features.bpm)]
            tracks = [t for t in tracks if in_range(t.features.bpm)]
        if not tracks:
            raise ValueError("No analysed tracks to plan")
        rng = random.Random(self.cfg.seed)
        ranks = _energy_ranks(tracks)
        pair = {(a.id, b.id): self.pair_cost(a, b) for a in tracks for b in tracks if a is not b}
        n = len(tracks)

        # greedy: start near the arc's opening energy, then cheapest next step
        target0 = arc_value(self.cfg.arc, 0.0)
        remaining = list(tracks)
        cur = min(remaining, key=lambda t: abs(ranks[t.id] - target0))
        order = [cur]
        remaining.remove(cur)
        while remaining:
            x = len(order) / (n - 1)
            tgt = arc_value(self.cfg.arc, x)
            nxt = min(remaining, key=lambda t: pair[(cur.id, t.id)]
                      + self.cfg.w_energy * abs(ranks[t.id] - tgt))
            order.append(nxt)
            remaining.remove(nxt)
            cur = nxt

        cost = self.set_cost(order, ranks, pair)
        best, best_cost = list(order), cost
        if n > 2:
            temp = max(0.5, cost / n)
            for it in range(self.cfg.iterations):
                cand = list(order)
                i, j = sorted(rng.sample(range(n), 2))
                move = rng.random()
                if move < 0.4:
                    cand[i:j + 1] = reversed(cand[i:j + 1])
                elif move < 0.7:
                    cand[i], cand[j] = cand[j], cand[i]
                else:
                    cand.insert(j, cand.pop(i))
                cc = self.set_cost(cand, ranks, pair)
                t = temp * (1 - it / self.cfg.iterations) + 1e-3
                if cc < cost or rng.random() < math.exp((cost - cc) / t):
                    order, cost = cand, cc
                    if cc < best_cost:
                        best, best_cost = list(cand), cc
        return SetPlan(tracks=best, transitions=self._transitions(best),
                       cost=best_cost, arc=self.cfg.arc, left_out=left_out)

    def _transitions(self, order: list[Track]) -> list[Transition]:
        out = []
        for a, b in zip(order, order[1:]):
            m, d = tempo_relation(a.features.bpm, b.features.bpm)
            pct = (2 ** d - 1) * 100
            out.append(Transition(
                from_track=a, to_track=b,
                tempo_ratio=a.features.bpm / (b.features.bpm * m),
                tempo_change_pct=pct,
                harmonic=harmonic_distance(a.features.camelot, b.features.camelot),
                beatmatchable=abs(pct) / 100 <= self.cfg.max_stretch,
            ))
        return out

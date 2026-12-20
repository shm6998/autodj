"""Match streaming tracks to local audio files (ISRC first, then fuzzy name + duration)."""
from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

from ..models import Track

_JUNK = re.compile(r"\s*[\(\[](feat\.?|ft\.?|with|remaster|remastered|radio edit|original mix)[^\)\]]*[\)\]]",
                   re.I)


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    s = _JUNK.sub("", s.lower())
    s = re.sub(r"\s+-\s+(\d{4}\s+)?remaster(ed)?.*$", "", s)
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def similarity(a: Track, b: Track) -> float:
    t = SequenceMatcher(None, norm(a.title), norm(b.title)).ratio()
    art_a, art_b = norm(a.artist.split(",")[0]), norm(b.artist.split(",")[0])
    ar = SequenceMatcher(None, art_a, art_b).ratio() if art_a and art_b else 0.5
    score = 0.65 * t + 0.35 * ar
    if a.duration and b.duration:
        diff = abs(a.duration - b.duration)
        score -= 0.0 if diff < 4 else min(0.3, diff / 100)
    return score


def match_tracks(remote: list[Track], local: list[Track], threshold: float = 0.82) -> dict[str, Track]:
    """Return {remote track id: local track}."""
    by_isrc = {t.hints.get("isrc"): t for t in local if t.hints.get("isrc")}
    out = {}
    for r in remote:
        isrc = r.hints.get("isrc")
        if isrc and isrc in by_isrc:
            out[r.id] = by_isrc[isrc]
            continue
        best = max(local, key=lambda l: similarity(r, l), default=None)
        if best is not None and similarity(r, best) >= threshold:
            out[r.id] = best
    return out

"""Camelot wheel: harmonic-mixing compatibility between keys."""
from __future__ import annotations

# Camelot numbers for major (B) and minor (A) keys by tonic
_MAJOR = {"B": 1, "F#": 2, "C#": 3, "G#": 4, "D#": 5, "A#": 6,
          "F": 7, "C": 8, "G": 9, "D": 10, "A": 11, "E": 12}
_MINOR = {"G#": 1, "D#": 2, "A#": 3, "F": 4, "C": 5, "G": 6,
          "D": 7, "A": 8, "E": 9, "B": 10, "F#": 11, "C#": 12}
_FLATS = {"Db": "C#", "Eb": "D#", "Gb": "F#", "Ab": "G#", "Bb": "A#"}


def key_to_camelot(key: str) -> str:
    tonic, mode = key.split()
    tonic = _FLATS.get(tonic, tonic)
    return f"{_MAJOR[tonic]}B" if mode.lower().startswith("maj") else f"{_MINOR[tonic]}A"


def parse(code: str) -> tuple[int, str]:
    return int(code[:-1]), code[-1].upper()


def harmonic_distance(a: str, b: str) -> float:
    """0 = same key; 1 = classic compatible move; larger = clashier."""
    na, la = parse(a)
    nb, lb = parse(b)
    step = min((na - nb) % 12, (nb - na) % 12)
    if la == lb:
        if step == 0:
            return 0.0
        if step == 1:
            return 1.0          # +/-1 on the wheel
        if step == 2:
            return 2.0          # "energy boost" (+2) - usable, a bit bolder
        if step == 7:
            return 2.0          # +/-1 semitone modulation
        return 2.0 + step
    # relative major/minor share a number
    if step == 0:
        return 1.0
    if step == 1:
        return 2.5              # diagonal move
    return 3.5 + step

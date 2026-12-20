import pytest
from synth import make_track

from autodj.analysis.features import analyze_signal


@pytest.mark.parametrize("bpm", [100.0, 122.0, 124.0, 128.0, 140.0])
def test_tempo_detection(bpm):
    y, sr = make_track(bpm=bpm, seconds=40)
    f = analyze_signal(y, sr)
    assert abs(f.bpm - bpm) / bpm < 0.01, f.bpm


def test_beat_phase():
    y, sr = make_track(bpm=125.0, seconds=40, intro=1.0)
    f = analyze_signal(y, sr)
    period = 60 / 125
    # first beat should sit on the synthetic grid (1.0 s + k*period), within 25 ms
    off = (f.first_beat - 1.0) % period
    assert min(off, period - off) < 0.025, f.first_beat
    assert 0.9 < f.first_beat < 1.6


@pytest.mark.parametrize("key,camelot", [("A minor", "8A"), ("C major", "8B"),
                                         ("F# minor", "11A"), ("G major", "9B")])
def test_key_detection(key, camelot):
    y, sr = make_track(key=key, seconds=30)
    f = analyze_signal(y, sr)
    assert f.camelot == camelot, (f.key, f.camelot)


def test_energy_ordering():
    lo = analyze_signal(*make_track(energy=0.2, seconds=30))
    hi = analyze_signal(*make_track(energy=1.0, seconds=30))
    assert hi.energy > lo.energy

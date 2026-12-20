import numpy as np
from synth import make_track

from autodj.analysis.audio_io import resample
from autodj.analysis.features import analyze_signal
from autodj.mixer.engine import SR, MixConfig, MixEngine
from autodj.models import Track
from autodj.sequencer.planner import Planner


def _tracks():
    specs = [(124, "A minor", 0.5), (127, "E minor", 0.9), (122, "C major", 0.3)]
    tracks, audio = [], {}
    for i, (bpm, key, e) in enumerate(specs):
        y, sr = make_track(bpm=bpm, key=key, seconds=45, energy=e, intro=0.5, seed=i)
        t = Track(id=str(i), title=f"{bpm}")
        t.features = analyze_signal(y, sr)
        a = resample(y[:, None], sr, SR)
        audio[t.id] = np.repeat(a, 2, axis=1)
        tracks.append(t)
    return tracks, audio


def test_render_continuous_and_bounded():
    tracks, audio = _tracks()
    plan = Planner().plan(tracks)
    eng = MixEngine(MixConfig(max_play=15), loader=lambda t: audio[t.id])
    starts = []
    out = np.concatenate(list(eng.stream(plan, on_track=lambda t, s: starts.append(s))))
    assert out.ndim == 2 and out.shape[1] == 2
    assert np.abs(out).max() <= 1.0
    assert len(starts) == 3 and starts == sorted(starts)
    # mix shorter than tracks back to back (overlaps happened)
    assert len(out) / SR < sum(t.features.duration for t in tracks)
    # no dead air longer than 0.5 s in the middle of the mix
    win = SR // 10
    rms = np.sqrt((out[: len(out) // win * win, 0].reshape(-1, win) ** 2).mean(1))
    body = rms[10:-30]
    quiet = (body < 1e-3).astype(int)
    run = max((len(s) for s in "".join(map(str, quiet)).split("0")), default=0)
    assert run < 5


def test_beats_aligned_in_overlap():
    tracks, audio = _tracks()
    plan = Planner().plan(tracks)
    eng = MixEngine(MixConfig(max_play=15), loader=lambda t: audio[t.id])
    out = np.concatenate(list(eng.stream(plan)))[:, 0]
    # analyse the rendered mix: a clean beat-match keeps one strong tempo
    from autodj.analysis.audio_io import resample as rs
    f = analyze_signal(rs(out[:, None], SR, 22050)[:, 0], 22050)
    assert 115 < f.bpm < 135

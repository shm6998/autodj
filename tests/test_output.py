import numpy as np

from autodj.output.devices import DriftTracker, _resample_block, chirp, estimate_delay


def test_delay_estimation():
    sr = 44100
    ref = chirp(sr)
    rec = np.zeros(sr * 2, np.float32)
    d = int(0.187 * sr)
    rec[d:d + len(ref)] += 0.3 * ref
    rec += 0.02 * np.random.default_rng(0).standard_normal(len(rec)).astype(np.float32)
    assert abs(estimate_delay(ref, rec, sr) - 187) < 1.0


def test_drift_tracker_direction():
    dt = DriftTracker(target=10000)
    assert dt.update(20000) > 1.0      # too full -> device is slow
    dt2 = DriftTracker(target=10000)
    assert dt2.update(0) < 1.0


def test_resample_block_continuity():
    sr = 44100
    t = np.arange(sr) / sr
    x = np.stack([np.sin(2 * np.pi * 440 * t)] * 2, 1).astype(np.float32)
    st = {}
    out = np.concatenate([_resample_block(x[i:i + 4096], 1.003, st) for i in range(0, len(x), 4096)])
    assert abs(len(out) / len(x) - 1.003) < 0.002
    assert np.abs(np.diff(out[:, 0])).max() < 0.08    # no clicks at block joins

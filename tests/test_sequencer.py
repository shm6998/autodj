from autodj.models import Track, TrackFeatures
from autodj.sequencer.camelot import harmonic_distance, key_to_camelot
from autodj.sequencer.planner import Planner, PlannerConfig, tempo_relation


def T(i, bpm, key, energy):
    return Track(id=str(i), title=f"t{i}", features=TrackFeatures(
        bpm=bpm, beat_offset=0, key=key, camelot=key_to_camelot(key), key_confidence=0.9,
        energy=energy, duration=200, first_beat=0, last_beat=200))


def test_camelot():
    assert key_to_camelot("A minor") == "8A"
    assert key_to_camelot("Bb major") == "6B"
    assert harmonic_distance("8A", "8A") == 0
    assert harmonic_distance("8A", "9A") == 1
    assert harmonic_distance("12A", "1A") == 1
    assert harmonic_distance("8A", "8B") == 1
    assert harmonic_distance("8A", "3B") > 3


def test_half_double_time():
    m, d = tempo_relation(128, 64)
    assert m == 2 and abs(d) < 1e-9


def test_plan_follows_energy_arc_and_tempo():
    tracks = [T(0, 122, "A minor", 0.3), T(1, 124, "E minor", 0.5), T(2, 126, "B minor", 0.7),
              T(3, 128, "F# minor", 0.9), T(4, 125, "D major", 0.6), T(5, 90, "C# major", 0.4)]
    plan = Planner(PlannerConfig(arc="party")).plan(tracks)
    assert len(plan.tracks) == 6
    ids = [t.id for t in plan.tracks]
    assert ids.index("3") > ids.index("0")          # peak comes after the opener
    bm = sum(tr.beatmatchable for tr in plan.transitions)
    assert bm >= 4                                   # only the 90 BPM outlier can break a mix


def test_plan_beats_random_order():
    import random
    rng = random.Random(1)
    keys = ["A minor", "E minor", "C major", "G major", "D minor", "F major", "B minor", "A major"]
    tracks = [T(i, rng.uniform(118, 130), rng.choice(keys), rng.random()) for i in range(30)]
    p = Planner()
    plan = p.plan(tracks)
    from autodj.sequencer.planner import _energy_ranks
    ranks = _energy_ranks(tracks)
    pair = {(a.id, b.id): p.pair_cost(a, b) for a in tracks for b in tracks if a is not b}
    shuffled = tracks[:]
    rng.shuffle(shuffled)
    assert plan.cost < 0.6 * p.set_cost(shuffled, ranks, pair)


def test_bpm_range_leaves_out_outliers():
    tracks = [T(0, 124, "A minor", 0.5), T(1, 126, "E minor", 0.7), T(2, 95, "C major", 0.4),
              T(3, 64, "A minor", 0.6)]
    plan = Planner(PlannerConfig(bpm_range=(118, 132))).plan(tracks)
    assert {t.id for t in plan.tracks} == {"0", "1", "3"}      # 64 BPM counts as half-time 128
    assert [t.id for t in plan.left_out] == ["2"]

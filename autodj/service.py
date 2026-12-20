"""High-level operations shared by the CLI and the desktop app."""
from __future__ import annotations

from typing import Callable

from .models import Track
from .sequencer.planner import Planner, PlannerConfig, SetPlan

Log = Callable[[str], None]


def import_spotify(ref: str, music_folder: str | None = None, log: Log = print) -> tuple[str, list[Track], list[Track]]:
    """Returns (playlist name, tracks with features, tracks with no tempo data)."""
    from .analysis.providers import GetSongBPMProvider, OverridesProvider, ReccoBeatsProvider, enrich
    from .sources.spotify import SpotifySource, parse_playlist_ref
    pl = SpotifySource().load_playlist(parse_playlist_ref(ref))
    log(f"Imported '{pl.name}': {len(pl.tracks)} tracks")
    tracks = pl.tracks
    if music_folder:
        from .sources.matcher import match_tracks
        local = analyze_folder(music_folder, log)
        m = match_tracks(tracks, local)
        for t in tracks:
            if t.id in m:
                t.features, t.path = m[t.id].features, m[t.id].path
                t.hints["features_source"] = "local-analysis"
        log(f"Matched {len(m)} tracks to your files")
    missing = enrich(tracks, [OverridesProvider(), ReccoBeatsProvider(), GetSongBPMProvider()], log=log)
    return pl.name, [t for t in tracks if t.features], missing


def analyze_folder(folder: str, log: Log = print) -> list[Track]:
    from .analysis.cache import analyze_tracks
    from .sources.local import LocalSource
    src = LocalSource(folder)
    pl = src.load_playlist(str(src.root))

    def prog(i, t, err):
        if err:
            log(f"  ! {t.label}: {err}")
        else:
            f = t.features
            log(f"  {i + 1}/{len(pl.tracks)} {t.label}: {f.bpm:.1f} BPM {f.camelot} energy {f.energy:.2f}")

    return analyze_tracks(pl.tracks, progress=prog)


def make_plan(tracks: list[Track], arc: str = "party", bpm_range: tuple[float, float] | None = None) -> SetPlan:
    return Planner(PlannerConfig(arc=arc, bpm_range=bpm_range)).plan(tracks)


def parse_bpm_range(text: str | None) -> tuple[float, float] | None:
    if not text or not text.strip():
        return None
    lo, hi = (float(x) for x in text.replace(" ", "").split("-"))
    return (min(lo, hi), max(lo, hi))


def save_plan_to_spotify(plan: SetPlan, name: str, description: str = "") -> str:
    from .player.spotify_player import plan_uris
    from .sources.spotify import SpotifySource
    pid = SpotifySource().save_as_playlist(plan_uris(plan), name, description)
    return f"https://open.spotify.com/playlist/{pid}"

"""JSON cache so each file is analysed once (keyed by path + size + mtime)."""
from __future__ import annotations

import json
import os
from pathlib import Path

from ..models import Track, TrackFeatures
from .features import analyze_file

DEFAULT_CACHE = Path(os.environ.get("AUTODJ_CACHE", Path.home() / ".autodj" / "analysis.json"))


class AnalysisCache:
    def __init__(self, path: str | os.PathLike = DEFAULT_CACHE):
        self.path = Path(path)
        self._data: dict = {}
        if self.path.exists():
            try:
                self._data = json.loads(self.path.read_text())
            except json.JSONDecodeError:
                self._data = {}

    @staticmethod
    def _key(path: str) -> str:
        st = os.stat(path)
        return f"{os.path.abspath(path)}|{st.st_size}|{int(st.st_mtime)}"

    def get_or_analyze(self, track: Track) -> TrackFeatures:
        if track.path is None:
            raise ValueError(f"No audio available for {track.label}")
        k = self._key(track.path)
        if k in self._data:
            return TrackFeatures.from_dict(self._data[k])
        feats = analyze_file(track.path)
        self._data[k] = feats.to_dict()
        return feats

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self._data, indent=1))


def analyze_tracks(tracks: list[Track], cache: AnalysisCache | None = None,
                   progress=None) -> list[Track]:
    cache = cache or AnalysisCache()
    done = []
    for i, t in enumerate(tracks):
        if t.path:
            try:
                t.features = cache.get_or_analyze(t)
                t.duration = t.features.duration
            except Exception as e:  # unreadable file: skip, but report
                if progress:
                    progress(i, t, e)
                continue
            done.append(t)
            if progress:
                progress(i, t, None)
    cache.save()
    return done

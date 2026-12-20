"""Feature providers for tracks we cannot (or may not) analyse ourselves.

Order of preference for a streaming track:
  1. matched local file -> our own analysis (exact beat grid, needed for mixing)
  2. ReccoBeats (no key needed; Spotify-style features by Spotify ID)
  3. GetSongBPM (needs a free API key + backlink; BPM and key by artist/title)
  4. user override file (~/.autodj/overrides.json)
Metadata features are good enough to *order* a set, not to beat-match it.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from ..models import Track, TrackFeatures
from ..sequencer.camelot import key_to_camelot

PITCHES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
UA = {"User-Agent": "AutoDJ/0.1"}


def _get_json(url: str, headers: dict | None = None, opener=urllib.request.urlopen):
    for attempt in range(4):
        req = urllib.request.Request(url, headers={**UA, **(headers or {})})
        try:
            with opener(req, timeout=20) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < 3:
                time.sleep(float(e.headers.get("Retry-After", "2")))
                continue
            if e.code == 404:
                return None
            raise
    return None


def features_from_metadata(tempo: float, key: int | None, mode: int | None,
                           energy: float, duration: float) -> TrackFeatures:
    if key is None or key < 0:
        key_name, conf = "C major", 0.0
    else:
        key_name = f"{PITCHES[key]} {'major' if mode == 1 else 'minor'}"
        conf = 0.6
    return TrackFeatures(bpm=float(tempo), beat_offset=0.0, key=key_name,
                         camelot=key_to_camelot(key_name), key_confidence=conf,
                         energy=float(energy), duration=duration,
                         first_beat=0.0, last_beat=duration)


class FeatureProvider:
    name = "base"

    def fetch(self, tracks: list[Track]) -> dict[str, TrackFeatures]:
        raise NotImplementedError


class ReccoBeatsProvider(FeatureProvider):
    """https://api.reccobeats.com/v1 - free, no auth, Spotify IDs accepted."""
    name = "reccobeats"
    base = "https://api.reccobeats.com/v1"

    def __init__(self, opener=urllib.request.urlopen):
        self._open = opener

    def fetch(self, tracks: list[Track]) -> dict[str, TrackFeatures]:
        out: dict[str, TrackFeatures] = {}
        by_id = {t.id: t for t in tracks if t.source == "spotify"}
        ids = list(by_id)
        for i in range(0, len(ids), 40):
            chunk = ids[i:i + 40]
            data = _get_json(f"{self.base}/audio-features?ids={','.join(chunk)}", opener=self._open)
            for row in (data or {}).get("content", []):
                sid = _spotify_id_from(row.get("href", "")) or row.get("spotifyId")
                if sid not in by_id or not row.get("tempo"):
                    continue
                t = by_id[sid]
                f = features_from_metadata(row["tempo"], row.get("key"), row.get("mode"),
                                           row.get("energy", 0.5), t.duration)
                t.hints.update({k: row[k] for k in ("valence", "danceability") if k in row})
                out[sid] = f
        return out


def _spotify_id_from(href: str) -> str | None:
    if "open.spotify.com/track/" in href:
        return href.rsplit("/", 1)[-1].split("?")[0]
    return None


class GetSongBPMProvider(FeatureProvider):
    """https://getsongbpm.com/api - set AUTODJ_GETSONGBPM_KEY. Requires a backlink."""
    name = "getsongbpm"
    base = "https://api.getsong.co"

    def __init__(self, api_key: str | None = None, opener=urllib.request.urlopen):
        self.key = api_key or os.environ.get("AUTODJ_GETSONGBPM_KEY", "")
        self._open = opener

    def fetch(self, tracks: list[Track]) -> dict[str, TrackFeatures]:
        if not self.key:
            return {}
        out = {}
        for t in tracks:
            artist = t.artist.split(",")[0].strip()
            q = urllib.parse.quote(f"song:{t.title} artist:{artist}")
            data = _get_json(f"{self.base}/search/?api_key={self.key}&type=both&lookup={q}",
                             opener=self._open)
            hits = (data or {}).get("search") or []
            if not isinstance(hits, list) or not hits:
                continue
            h = hits[0]
            try:
                tempo = float(h.get("tempo"))
            except (TypeError, ValueError):
                continue
            key_of = (h.get("key_of") or "").replace("m", " minor") if h.get("key_of") else ""
            key, mode = _parse_key(key_of)
            out[t.id] = features_from_metadata(tempo, key, mode,
                                               float(h.get("danceability", 50)) / 100, t.duration)
        return out


def _parse_key(s: str) -> tuple[int | None, int | None]:
    s = s.strip().replace("♯", "#").replace("♭", "b")
    if not s:
        return None, None
    minor = "minor" in s or s.endswith("m")
    tonic = s.split()[0].rstrip("m")
    flats = {"Db": "C#", "Eb": "D#", "Gb": "F#", "Ab": "G#", "Bb": "A#"}
    tonic = flats.get(tonic, tonic)
    if tonic not in PITCHES:
        return None, None
    return PITCHES.index(tonic), 0 if minor else 1


class OverridesProvider(FeatureProvider):
    """Hand-entered values: {"<track id>": {"bpm": 124, "key": "A minor", "energy": 0.7}}"""
    name = "overrides"

    def __init__(self, path: str | os.PathLike | None = None):
        self.path = Path(path or Path(os.environ.get("AUTODJ_HOME", Path.home() / ".autodj")) / "overrides.json")

    def fetch(self, tracks: list[Track]) -> dict[str, TrackFeatures]:
        if not self.path.exists():
            return {}
        data = json.loads(self.path.read_text())
        out = {}
        for t in tracks:
            d = data.get(t.id)
            if d and d.get("bpm"):
                key = d.get("key", "C major")
                out[t.id] = TrackFeatures(bpm=float(d["bpm"]), beat_offset=0.0, key=key,
                                          camelot=key_to_camelot(key), key_confidence=0.8 if "key" in d else 0.0,
                                          energy=float(d.get("energy", 0.5)), duration=t.duration,
                                          last_beat=t.duration)
        return out


def enrich(tracks: list[Track], providers: list[FeatureProvider], log=print) -> list[Track]:
    """Fill track.features from providers in order; returns tracks still missing data."""
    missing = [t for t in tracks if t.features is None]
    for p in providers:
        if not missing:
            break
        try:
            got = p.fetch(missing)
        except Exception as e:  # network/API failure: try the next provider
            log(f"[{p.name}] failed: {e}")
            continue
        for t in missing:
            if t.id in got:
                t.features = got[t.id]
                t.hints["features_source"] = p.name
        log(f"[{p.name}] {len(got)} of {len(missing)} tracks")
        missing = [t for t in missing if t.features is None]
    return missing

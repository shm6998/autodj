"""Pluggable music-source connectors.

Every service (local files, Spotify, Apple Music, SoundCloud) implements
MusicSource. The rest of AutoDJ only talks to this interface.

Capability flags matter: some services let us read playlists but never hand
us raw audio (needed for beat-matched crossfades). The engine checks
`provides_raw_audio` and falls back to metadata-only behaviour.
"""
from __future__ import annotations

from abc import ABC, abstractmethod

from ..models import Playlist, Track


class MusicSource(ABC):
    name: str = "base"
    provides_raw_audio: bool = False

    @abstractmethod
    def list_playlists(self) -> list[Playlist]:
        """Playlists available on this source (tracks may be empty until loaded)."""

    @abstractmethod
    def load_playlist(self, playlist_id: str) -> Playlist:
        """Return a playlist with its tracks populated."""

    def audio_path(self, track: Track) -> str | None:
        """Local file path with decodable audio, or None if unavailable."""
        return track.path


_REGISTRY: dict[str, type[MusicSource]] = {}


def register(cls: type[MusicSource]) -> type[MusicSource]:
    _REGISTRY[cls.name] = cls
    return cls


def get_source_class(name: str) -> type[MusicSource]:
    try:
        return _REGISTRY[name]
    except KeyError:
        raise KeyError(f"Unknown source '{name}'. Available: {sorted(_REGISTRY)}") from None


def available_sources() -> list[str]:
    return sorted(_REGISTRY)

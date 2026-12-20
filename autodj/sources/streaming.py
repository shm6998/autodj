"""Placeholders for streaming connectors.

These are intentionally NOT implemented yet: what each service allows
(playlist read, audio features, raw audio access, mixing rights) is being
researched. Each stub records the open questions so the real connector
slots into the same MusicSource interface.
"""
from __future__ import annotations

from ..models import Playlist
from .base import MusicSource, register


class _PendingSource(MusicSource):
    notes = ""

    def __init__(self, *args, **kwargs):
        pass

    def list_playlists(self) -> list[Playlist]:
        raise NotImplementedError(f"{self.name} connector pending research: {self.notes}")

    def load_playlist(self, playlist_id: str) -> Playlist:
        return self.list_playlists()  # type: ignore[return-value]


@register
class AppleMusicSource(_PendingSource):
    name = "applemusic"
    notes = "MusicKit gives library/playlist access; DRM audio is not accessible for mixing."


@register
class SoundCloudSource(_PendingSource):
    name = "soundcloud"
    notes = "API registration and stream-URL terms need confirming."

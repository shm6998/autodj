"""Local audio files. A folder is a playlist; .m3u/.m3u8 files are playlists too."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

from ..models import Playlist, Track
from .base import MusicSource, register

AUDIO_EXTS = {".wav", ".flac", ".mp3", ".ogg", ".oga", ".aiff", ".aif", ".m4a"}


def _track_from_file(path: Path) -> Track:
    title, artist, duration, isrc = path.stem, "", 0.0, None
    try:
        import mutagen
        m = mutagen.File(str(path), easy=True)
        if m is not None:
            title = (m.get("title") or [title])[0]
            artist = (m.get("artist") or [""])[0]
            isrc = (m.get("isrc") or [None])[0]
            if getattr(m, "info", None) is not None:
                duration = float(getattr(m.info, "length", 0.0) or 0.0)
    except Exception:
        pass
    tid = hashlib.sha1(str(path.resolve()).encode()).hexdigest()[:16]
    return Track(id=tid, title=title, artist=artist, source="local",
                 path=str(path), duration=duration, hints={"isrc": isrc} if isrc else {})


@register
class LocalSource(MusicSource):
    name = "local"
    provides_raw_audio = True

    def __init__(self, root: str | os.PathLike):
        self.root = Path(root).expanduser()
        if not self.root.exists():
            raise FileNotFoundError(self.root)

    def _audio_files(self, folder: Path, recursive: bool) -> list[Path]:
        it = folder.rglob("*") if recursive else folder.iterdir()
        return sorted(p for p in it if p.is_file() and p.suffix.lower() in AUDIO_EXTS)

    def list_playlists(self) -> list[Playlist]:
        if self.root.is_file():
            return [self.load_playlist(str(self.root))]
        pls = [Playlist(id=str(self.root), name=self.root.name or str(self.root), source=self.name)]
        for p in sorted(self.root.rglob("*")):
            if p.is_dir() and self._audio_files(p, recursive=False):
                pls.append(Playlist(id=str(p), name=p.name, source=self.name))
            elif p.suffix.lower() in {".m3u", ".m3u8"}:
                pls.append(Playlist(id=str(p), name=p.stem, source=self.name))
        return pls

    def load_playlist(self, playlist_id: str) -> Playlist:
        p = Path(playlist_id)
        if p.is_file() and p.suffix.lower() in {".m3u", ".m3u8"}:
            files = []
            for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if line and not line.startswith("#"):
                    f = (p.parent / line) if not Path(line).is_absolute() else Path(line)
                    if f.exists():
                        files.append(f)
        else:
            files = self._audio_files(p, recursive=True)
        return Playlist(id=str(p), name=p.stem if p.is_file() else p.name, source=self.name,
                        tracks=[_track_from_file(f) for f in files])

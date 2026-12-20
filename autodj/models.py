"""Core data types shared by every layer."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Optional


@dataclass
class TrackFeatures:
    """What the analysis engine knows about a track."""
    bpm: float                      # tempo in beats per minute
    beat_offset: float              # seconds to first detected beat
    key: str                        # e.g. "A minor"
    camelot: str                    # e.g. "8A"
    key_confidence: float           # 0..1
    energy: float                   # 0..1, relative "intensity"
    duration: float                 # seconds
    first_beat: float = 0.0         # seconds; start of musical content
    last_beat: float = 0.0          # seconds; end of musical content

    def beat_period(self) -> float:
        return 60.0 / self.bpm

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "TrackFeatures":
        return cls(**d)


@dataclass
class Track:
    """A playable item from any source."""
    id: str                         # source-unique id
    title: str
    artist: str = ""
    source: str = "local"
    path: Optional[str] = None      # local audio file, if the source provides raw audio
    duration: float = 0.0
    features: Optional[TrackFeatures] = None
    # Metadata hints from streaming services (e.g. tempo) when raw audio is unavailable.
    hints: dict = field(default_factory=dict)

    @property
    def label(self) -> str:
        return f"{self.artist} - {self.title}" if self.artist else self.title


@dataclass
class Playlist:
    id: str
    name: str
    source: str
    tracks: list[Track] = field(default_factory=list)

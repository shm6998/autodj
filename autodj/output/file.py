"""Write the mix to a WAV file (for testing, or for playback anywhere)."""
from __future__ import annotations

from typing import Iterable

import numpy as np
import soundfile as sf


def render_to_wav(blocks: Iterable[np.ndarray], path: str, sr: int = 44100) -> float:
    n = 0
    with sf.SoundFile(path, "w", samplerate=sr, channels=2, subtype="PCM_16") as f:
        for b in blocks:
            f.write(b)
            n += len(b)
    return n / sr

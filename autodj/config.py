"""User settings in ~/.autodj/config.json (client ID, speakers, last playlist)."""
from __future__ import annotations

import json
import os
from pathlib import Path

HOME = Path(os.environ.get("AUTODJ_HOME", Path.home() / ".autodj"))
CONFIG_FILE = HOME / "config.json"

# Sam's personal Spotify app (PKCE, so the client ID is not a secret).
DEFAULTS = {"spotify_client_id": "0af8bda7e09a4635afc904de9e8b99f9"}


def load() -> dict:
    try:
        return json.loads(CONFIG_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def save(cfg: dict) -> None:
    HOME.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(cfg, indent=1))


def get(key: str, default=None):
    return load().get(key, DEFAULTS.get(key, default))


def set_value(key: str, value) -> None:
    cfg = load()
    cfg[key] = value
    save(cfg)

"""'Spotify mode': AutoDJ picks the order, Spotify's own player plays it.

AutoDJ never touches Spotify audio (Developer Policy III.7 / III.13). We
only send playback commands. Transitions use Spotify's own crossfade
setting in the app.

Two controllers, same interface:
  * SoloistPlayer - Spotify Soloist's local WebSocket API
                    (start Soloist with --ws 127.0.0.1:9090).
  * WebApiPlayer  - Web API /me/player endpoints, controlling any open
                    Spotify app/device (Premium required).
"""
from __future__ import annotations

import json
import urllib.request

from ..models import Track
from ..sequencer.planner import SetPlan


def plan_uris(plan: SetPlan) -> list[str]:
    return [t.hints.get("uri") or f"spotify:track:{t.id}" for t in plan.tracks]


class SoloistPlayer:
    def __init__(self, url: str = "ws://127.0.0.1:9090", connect=None):
        if connect is None:
            from websockets.sync.client import connect  # pip install websockets
        self._connect = connect
        self.url = url

    def _send(self, ws, msg: dict) -> None:
        ws.send(json.dumps({"type": "command", **msg}))

    def play_plan(self, plan: SetPlan) -> None:
        uris = plan_uris(plan)
        with self._connect(self.url) as ws:
            # first event tells us whether a user is logged in
            first = json.loads(ws.recv(timeout=5))
            if first.get("type") == "auth_state" and not first.get("logged_in"):
                raise RuntimeError("Soloist is running but not logged in to Spotify")
            self._send(ws, {"command": "play", "uri": uris[0]})
            # Soloist queues at most what we add; it shows 10 upcoming by default
            for uri in uris[1:]:
                self._send(ws, {"command": "add_to_queue", "uri": uri})


class WebApiPlayer:
    API = "https://api.spotify.com/v1/me/player"

    def __init__(self, auth, device_id: str | None = None, opener=urllib.request.urlopen):
        self.auth = auth
        self.device_id = device_id
        self._open = opener

    def _req(self, method: str, path: str, body: dict | None = None):
        url = self.API + path
        if self.device_id:
            url += ("&" if "?" in url else "?") + f"device_id={self.device_id}"
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {self.auth.access_token()}",
            "Content-Type": "application/json"})
        with self._open(req, timeout=20) as r:
            raw = r.read()
            return json.loads(raw) if raw else None

    def devices(self) -> list[dict]:
        return (self._req("GET", "/devices") or {}).get("devices", [])

    def play_plan(self, plan: SetPlan) -> None:
        uris = plan_uris(plan)
        # /play accepts a list of track URIs, played in order
        self._req("PUT", "/play", {"uris": uris[:100]})
        for uri in uris[100:]:
            self._req("POST", f"/queue?uri={uri}")

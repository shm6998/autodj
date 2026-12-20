"""Spotify playlist import (metadata only).

Uses the Authorization Code + PKCE flow, so no client secret is stored.
Setup (one time):
  1. Create an app at https://developer.spotify.com/dashboard (needs Premium
     on the Personal tier, max 5 users).
  2. Add redirect URI  http://127.0.0.1:8888/callback
  3. export AUTODJ_SPOTIFY_CLIENT_ID=<your client id>

Spotify audio is DRM-protected and its Developer Policy forbids analysing or
mixing it, so this source never provides raw audio. Tempo/key/energy come
from a FeatureProvider (see autodj.analysis.providers) or a matched local file.
"""
from __future__ import annotations

import base64
import hashlib
import http.server
import json
import os
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

from ..models import Playlist, Track
from .base import MusicSource, register

AUTH_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"
API = "https://api.spotify.com/v1"
SCOPES = ("playlist-read-private playlist-read-collaborative user-library-read "
          "user-read-playback-state user-modify-playback-state playlist-modify-private")
TOKEN_FILE = Path(os.environ.get("AUTODJ_HOME", Path.home() / ".autodj")) / "spotify_token.json"


class SpotifyAuth:
    def __init__(self, client_id: str | None = None,
                 redirect_uri: str = "http://127.0.0.1:8888/callback",
                 token_file: Path = TOKEN_FILE):
        from .. import config
        self.client_id = (client_id or os.environ.get("AUTODJ_SPOTIFY_CLIENT_ID")
                          or config.get("spotify_client_id", ""))
        self.redirect_uri = redirect_uri
        self.token_file = Path(token_file)
        self.token: dict | None = None
        if self.token_file.exists():
            self.token = json.loads(self.token_file.read_text())

    # -- PKCE helpers -------------------------------------------------------
    @staticmethod
    def make_pkce() -> tuple[str, str]:
        verifier = base64.urlsafe_b64encode(secrets.token_bytes(64)).rstrip(b"=").decode()
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        return verifier, challenge

    def authorize_url(self, challenge: str, state: str) -> str:
        q = {"client_id": self.client_id, "response_type": "code",
             "redirect_uri": self.redirect_uri, "code_challenge_method": "S256",
             "code_challenge": challenge, "scope": SCOPES, "state": state}
        return f"{AUTH_URL}?{urllib.parse.urlencode(q)}"

    def _post_token(self, data: dict) -> dict:
        body = urllib.parse.urlencode(data).encode()
        req = urllib.request.Request(TOKEN_URL, data=body,
                                     headers={"Content-Type": "application/x-www-form-urlencoded"})
        with urllib.request.urlopen(req, timeout=20) as r:
            tok = json.loads(r.read())
        tok["expires_at"] = time.time() + tok.get("expires_in", 3600) - 60
        if "refresh_token" not in tok and self.token:
            tok["refresh_token"] = self.token.get("refresh_token")
        self.token = tok
        self.token_file.parent.mkdir(parents=True, exist_ok=True)
        self.token_file.write_text(json.dumps(tok))
        try:
            os.chmod(self.token_file, 0o600)
        except OSError:
            pass
        return tok

    @property
    def logged_in(self) -> bool:
        return bool(self.token and self.token.get("refresh_token"))

    def logout(self) -> None:
        self.token = None
        if self.token_file.exists():
            self.token_file.unlink()

    def login(self, open_browser: bool = True, timeout: float = 300) -> dict:
        """Interactive login: opens the browser and catches the redirect locally."""
        if not self.client_id:
            raise RuntimeError("Set AUTODJ_SPOTIFY_CLIENT_ID (see autodj/sources/spotify.py)")
        verifier, challenge = self.make_pkce()
        state = secrets.token_urlsafe(16)
        parsed = urllib.parse.urlparse(self.redirect_uri)
        result: dict = {}

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                result.update({k: v[0] for k, v in qs.items()})
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"<h2>AutoDJ is connected to Spotify. You can close this tab.</h2>")

            def log_message(self, *a):
                pass

        srv = http.server.HTTPServer((parsed.hostname, parsed.port or 80), Handler)
        srv.timeout = timeout

        def serve():  # ignore stray requests (e.g. /favicon.ico) until the callback arrives
            deadline = time.time() + timeout
            while "code" not in result and "error" not in result and time.time() < deadline:
                srv.handle_request()

        th = threading.Thread(target=serve, daemon=True)
        th.start()
        url = self.authorize_url(challenge, state)
        print(f"Open this URL to log in to Spotify:\n{url}")
        if open_browser:
            webbrowser.open(url)
        th.join(timeout)
        srv.server_close()
        if result.get("state") != state or "code" not in result:
            raise RuntimeError(f"Spotify login failed: {result.get('error', 'no code received')}")
        return self._post_token({"grant_type": "authorization_code", "code": result["code"],
                                 "redirect_uri": self.redirect_uri, "client_id": self.client_id,
                                 "code_verifier": verifier})

    def access_token(self) -> str:
        if not self.token:
            raise RuntimeError("Not logged in to Spotify. Run: autodj spotify-login")
        if time.time() >= self.token.get("expires_at", 0):
            self._post_token({"grant_type": "refresh_token",
                              "refresh_token": self.token["refresh_token"],
                              "client_id": self.client_id})
        return self.token["access_token"]


class SpotifyClient:
    def __init__(self, auth: SpotifyAuth, opener=None):
        self.auth = auth
        self._open = opener or urllib.request.urlopen

    def get(self, url: str, params: dict | None = None) -> dict:
        if not url.startswith("http"):
            url = API + url
        if params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
        for attempt in range(5):
            req = urllib.request.Request(url, headers={"Authorization": f"Bearer {self.auth.access_token()}"})
            try:
                with self._open(req, timeout=20) as r:
                    return json.loads(r.read())
            except urllib.error.HTTPError as e:
                if e.code == 429 and attempt < 4:
                    time.sleep(float(e.headers.get("Retry-After", "2")))
                    continue
                raise
        raise RuntimeError("unreachable")

    def post(self, url: str, body: dict) -> dict:
        if not url.startswith("http"):
            url = API + url
        req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST", headers={
            "Authorization": f"Bearer {self.auth.access_token()}", "Content-Type": "application/json"})
        with self._open(req, timeout=20) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}

    def paged(self, url: str, params: dict | None = None):
        page = self.get(url, params)
        while True:
            yield from page.get("items", [])
            if not page.get("next"):
                break
            page = self.get(page["next"])


def track_from_spotify(obj: dict) -> Track | None:
    """Convert a Spotify track object (Feb-2026 'item' or legacy 'track' shape)."""
    if not obj or obj.get("type", "track") != "track" or not obj.get("id"):
        return None
    artists = ", ".join(a.get("name", "") for a in obj.get("artists", []))
    return Track(id=obj["id"], title=obj.get("name", ""), artist=artists, source="spotify",
                 duration=obj.get("duration_ms", 0) / 1000.0,
                 hints={"uri": obj.get("uri", f"spotify:track:{obj['id']}"),
                        "isrc": (obj.get("external_ids") or {}).get("isrc"),
                        "album": (obj.get("album") or {}).get("name")})


@register
class SpotifySource(MusicSource):
    name = "spotify"
    provides_raw_audio = False

    def __init__(self, client: SpotifyClient | None = None):
        self.client = client or SpotifyClient(SpotifyAuth())

    def list_playlists(self) -> list[Playlist]:
        pls = [Playlist(id="liked", name="Liked Songs", source=self.name)]
        for p in self.client.paged("/me/playlists", {"limit": 50}):
            pls.append(Playlist(id=p["id"], name=p.get("name", ""), source=self.name))
        return pls

    def load_playlist(self, playlist_id: str) -> Playlist:
        if playlist_id == "liked":
            items, name = self.client.paged("/me/tracks", {"limit": 50}), "Liked Songs"
        else:
            meta = self.client.get(f"/playlists/{playlist_id}", {"fields": "name"})
            name = meta.get("name", playlist_id)
            items = self.client.paged(f"/playlists/{playlist_id}/items", {"limit": 50})
        tracks = []
        for it in items:
            t = track_from_spotify(it.get("item") or it.get("track"))
            if t:
                tracks.append(t)
        return Playlist(id=playlist_id, name=name, source=self.name, tracks=tracks)

    def audio_path(self, track: Track) -> str | None:
        return None

    def save_as_playlist(self, uris: list[str], name: str, description: str = "") -> str:
        """Create a private playlist holding the ordered set; returns its ID."""
        pl = self.client.post("/me/playlists", {"name": name, "public": False,
                                                "description": description[:300]})
        for i in range(0, len(uris), 100):
            self.client.post(f"/playlists/{pl['id']}/items", {"uris": uris[i:i + 100]})
        return pl["id"]


def parse_playlist_ref(ref: str) -> str:
    """Accept a playlist ID, spotify:playlist:<id> URI, or open.spotify.com link."""
    ref = ref.strip()
    if ref.lower() in {"liked", "liked songs"}:
        return "liked"
    if ref.startswith("spotify:playlist:"):
        return ref.rsplit(":", 1)[-1]
    if "open.spotify.com" in ref:
        path = urllib.parse.urlparse(ref).path.rstrip("/")
        parts = path.split("/")
        if "playlist" in parts:
            return parts[parts.index("playlist") + 1]
        raise ValueError(f"Not a playlist link: {ref}")
    return ref

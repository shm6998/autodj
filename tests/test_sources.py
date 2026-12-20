import io
import json
import urllib.request

from synth import write_track

from autodj.analysis.providers import ReccoBeatsProvider, enrich
from autodj.models import Track
from autodj.sources.local import LocalSource
from autodj.sources.matcher import match_tracks
from autodj.sources.spotify import SpotifySource, parse_playlist_ref, track_from_spotify


class FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass


def test_parse_playlist_ref():
    assert parse_playlist_ref("https://open.spotify.com/playlist/37i9dQZF1DX?si=abc") == "37i9dQZF1DX"
    assert parse_playlist_ref("spotify:playlist:abc123") == "abc123"
    assert parse_playlist_ref("Liked") == "liked"


def test_track_from_spotify_both_shapes():
    obj = {"id": "x1", "name": "Song", "type": "track", "duration_ms": 200000, "uri": "spotify:track:x1",
           "artists": [{"name": "A"}, {"name": "B"}], "external_ids": {"isrc": "USX"}}
    t = track_from_spotify(obj)
    assert t.artist == "A, B" and t.hints["isrc"] == "USX" and t.duration == 200
    assert track_from_spotify({"type": "episode", "id": "e"}) is None


def test_spotify_source_pagination():
    pages = {
        "/playlists/P?fields=name": {"name": "House"},
        "/playlists/P/items?limit=50": {"items": [{"item": {"id": "a", "name": "A", "type": "track"}}],
                                        "next": "https://api.spotify.com/v1/next2"},
        "next2": {"items": [{"track": {"id": "b", "name": "B", "type": "track"}}], "next": None},
    }

    class Auth:
        def access_token(self):
            return "tok"

    def opener(req, timeout=0):
        url = req.full_url.replace("https://api.spotify.com/v1", "")
        key = "next2" if url.endswith("next2") else url
        return FakeResp(json.dumps(pages[key]).encode())

    from autodj.sources.spotify import SpotifyClient
    pl = SpotifySource(SpotifyClient(Auth(), opener)).load_playlist("P")
    assert pl.name == "House" and [t.id for t in pl.tracks] == ["a", "b"]


def test_reccobeats_parsing():
    resp = {"content": [{"id": "uuid", "href": "https://open.spotify.com/track/a", "tempo": 124.0,
                         "key": 9, "mode": 0, "energy": 0.8, "valence": 0.6}]}
    prov = ReccoBeatsProvider(opener=lambda req, timeout=0: FakeResp(json.dumps(resp).encode()))
    tracks = [Track(id="a", title="A", source="spotify", duration=180),
              Track(id="b", title="B", source="spotify", duration=180)]
    missing = enrich(tracks, [prov], log=lambda s: None)
    assert tracks[0].features.camelot == "8A" and tracks[0].features.bpm == 124
    assert [t.id for t in missing] == ["b"]


def test_local_source_and_matching(tmp_path):
    write_track(str(tmp_path / "Artist One - Deep Groove.wav"), seconds=5)
    write_track(str(tmp_path / "Other - Night Drive.wav"), seconds=5)
    pl = LocalSource(tmp_path).load_playlist(str(tmp_path))
    assert len(pl.tracks) == 2
    for t in pl.tracks:  # filenames carry "artist - title"
        t.artist, t.title = t.title.split(" - ")
    remote = [Track(id="s1", title="Deep Groove (Original Mix)", artist="Artist One", source="spotify"),
              Track(id="s2", title="Something Else", artist="Nobody", source="spotify")]
    m = match_tracks(remote, pl.tracks)
    assert "s1" in m and "s2" not in m

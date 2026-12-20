"""AutoDJ command line.

  autodj spotify-login                      link your Spotify account (once)
  autodj spotify-plan <playlist link>       import, look up BPM/key/energy, order the set
  autodj spotify-play <playlist link>       ...and play it through Spotify (Soloist or app)
  autodj analyze <folder>                   analyse local files (BPM, key, energy)
  autodj plan <folder>                      order local files into a set
  autodj render <folder> out.wav            render a beat-matched mix to a file
  autodj play <folder> -d 3 -d 5            play the mix on several speakers at once
  autodj devices                            list output devices
  autodj calibrate -d 3 -d 5 --mic 1        measure per-speaker delays
  autodj capacity -d 3 -d 5 -d 7            add speakers one by one, check for dropouts
"""
from __future__ import annotations

import argparse
import json
import sys

from .models import Track


def _plan(tracks: list[Track], arc: str, bpm_range: str | None = None):
    from .sequencer.planner import Planner, PlannerConfig
    rng = tuple(float(x) for x in bpm_range.split("-")) if bpm_range else None
    return Planner(PlannerConfig(arc=arc, bpm_range=rng)).plan(tracks)


def _local_tracks(folder: str) -> list[Track]:
    from .analysis.cache import analyze_tracks
    from .sources.local import LocalSource
    src = LocalSource(folder)
    pl = src.load_playlist(str(src.root))

    def prog(i, t, err):
        msg = f"  ! {t.label}: {err}" if err else f"  {i + 1}/{len(pl.tracks)} {t.label}: " \
              f"{t.features.bpm:.1f} BPM {t.features.camelot} energy {t.features.energy:.2f}"
        print(msg, file=sys.stderr)

    return analyze_tracks(pl.tracks, progress=prog)


def _spotify_tracks(ref: str, music_folder: str | None) -> list[Track]:
    from .analysis.providers import (GetSongBPMProvider, OverridesProvider,
                                     ReccoBeatsProvider, enrich)
    from .sources.spotify import SpotifySource, parse_playlist_ref
    pl = SpotifySource().load_playlist(parse_playlist_ref(ref))
    print(f"Imported '{pl.name}': {len(pl.tracks)} tracks", file=sys.stderr)
    tracks = pl.tracks
    if music_folder:
        from .sources.matcher import match_tracks
        local = _local_tracks(music_folder)
        m = match_tracks(tracks, local)
        for t in tracks:
            if t.id in m:
                t.features = m[t.id].features
                t.path = m[t.id].path
                t.hints["features_source"] = "local-analysis"
        print(f"Matched {len(m)} tracks to local files", file=sys.stderr)
    missing = enrich(tracks, [OverridesProvider(), ReccoBeatsProvider(), GetSongBPMProvider()],
                     log=lambda s: print(s, file=sys.stderr))
    if missing:
        print(f"No tempo data for {len(missing)} tracks (left out; add them to "
              f"~/.autodj/overrides.json):", file=sys.stderr)
        for t in missing:
            print(f"  {t.id}  {t.label}", file=sys.stderr)
    return [t for t in tracks if t.features]


def _devices(args):
    from .output.devices import DeviceConfig
    delays = args.delay or []
    trims = args.trim or []
    out = []
    for i, d in enumerate(args.device or []):
        dev = int(d) if str(d).isdigit() else d
        out.append(DeviceConfig(device=dev, name=str(d),
                                delay_ms=delays[i] if i < len(delays) else 0.0,
                                trim_db=trims[i] if i < len(trims) else 0.0))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="autodj", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add_dev(p):
        p.add_argument("-d", "--device", action="append", help="output device index or name (repeat)")
        p.add_argument("--delay", type=float, action="append", help="per-device delay ms (repeat, in order)")
        p.add_argument("--trim", type=float, action="append", help="per-device trim dB (repeat, in order)")

    sub.add_parser("spotify-login")
    for name in ("spotify-plan", "spotify-play"):
        p = sub.add_parser(name)
        p.add_argument("playlist", help="Spotify playlist link, URI, ID, or 'liked'")
        p.add_argument("--arc", default="party")
        p.add_argument("--music-folder", help="match tracks to your own files for real analysis")
        p.add_argument("--bpm-range", help="keep only tracks in this tempo window, e.g. 118-132")
        p.add_argument("--save", metavar="NAME", help="save the ordered set as a new private playlist")
        if name == "spotify-play":
            p.add_argument("--player", choices=["soloist", "app"], default="soloist")
            p.add_argument("--soloist-url", default="ws://127.0.0.1:9090")
    p = sub.add_parser("analyze"); p.add_argument("folder")
    p = sub.add_parser("plan"); p.add_argument("folder"); p.add_argument("--arc", default="party")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("render"); p.add_argument("folder"); p.add_argument("out")
    p.add_argument("--arc", default="party"); p.add_argument("--max-play", type=float)
    p = sub.add_parser("play"); p.add_argument("folder"); p.add_argument("--arc", default="party")
    p.add_argument("--max-play", type=float); add_dev(p)
    sub.add_parser("devices")
    p = sub.add_parser("calibrate"); add_dev(p); p.add_argument("--mic")
    p = sub.add_parser("capacity"); add_dev(p); p.add_argument("--seconds", type=float, default=20)
    args = ap.parse_args(argv)

    if args.cmd == "spotify-login":
        from .sources.spotify import SpotifyAuth
        SpotifyAuth().login()
        print("Logged in.")
    elif args.cmd in ("spotify-plan", "spotify-play"):
        plan = _plan(_spotify_tracks(args.playlist, args.music_folder), args.arc, args.bpm_range)
        print(plan.summary())
        if args.save:
            from .player.spotify_player import plan_uris
            from .sources.spotify import SpotifySource
            pid = SpotifySource().save_as_playlist(plan_uris(plan), args.save,
                                                   f"AutoDJ {args.arc} set from {args.playlist}")
            print(f"Saved: https://open.spotify.com/playlist/{pid}")
            print("Open it in Spotify and tap 'Mix' once so Spotify blends the transitions.")
        if args.cmd == "spotify-play":
            from .player.spotify_player import SoloistPlayer, WebApiPlayer
            if args.player == "soloist":
                SoloistPlayer(args.soloist_url).play_plan(plan)
            else:
                from .sources.spotify import SpotifyAuth
                WebApiPlayer(SpotifyAuth()).play_plan(plan)
            print("Sent the set to Spotify. For beat-matched blends, play the saved playlist with Mix on.")
    elif args.cmd == "analyze":
        _local_tracks(args.folder)
    elif args.cmd == "plan":
        plan = _plan(_local_tracks(args.folder), args.arc)
        if args.json:
            print(json.dumps([{"title": t.label, **t.features.to_dict()} for t in plan.tracks], indent=1))
        else:
            print(plan.summary())
    elif args.cmd in ("render", "play"):
        from .mixer.engine import MixConfig, MixEngine
        plan = _plan(_local_tracks(args.folder), args.arc)
        print(plan.summary())
        eng = MixEngine(MixConfig(max_play=args.max_play))
        blocks = eng.stream(plan, on_track=lambda t, s: print(f"[{s / 60:5.1f} min] {t.label}"))
        if args.cmd == "render":
            from .output.file import render_to_wav
            secs = render_to_wav(blocks, args.out)
            print(f"Wrote {args.out} ({secs / 60:.1f} min)")
        else:
            from .output.devices import WIFI_WARNING, MultiDeviceOutput
            devs = _devices(args)
            if not devs:
                ap.error("pass at least one --device (see: autodj devices)")
            print(WIFI_WARNING)
            out = MultiDeviceOutput(devs)
            out.play(blocks)
            print(out.stats())
    elif args.cmd == "devices":
        from .output.devices import list_output_devices
        for d in list_output_devices():
            bt = "  (Bluetooth?)" if d["bluetooth_guess"] else ""
            print(f"{d['index']:>3}  {d['name']}  [{d['hostapi']}]{bt}")
    elif args.cmd == "calibrate":
        from .output.devices import calibrate
        mic = int(args.mic) if args.mic and args.mic.isdigit() else args.mic
        delays = calibrate(_devices(args), mic)
        print("Use: " + " ".join(f"--delay {d}" for d in delays))
    elif args.cmd == "capacity":
        from .output.devices import WIFI_WARNING, capacity_test
        print(WIFI_WARNING)
        for r in capacity_test(_devices(args), args.seconds):
            print(f"{r['speakers']} speaker(s): {'OK' if r['ok'] else 'DROPOUTS'}  {r['detail']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

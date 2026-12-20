# AutoDJ (prototype v0.1)

Plans DJ sets from your playlists and plays them, on one or several speakers.

## Two modes

**Spotify mode (phase 1, works without owning files).** AutoDJ imports a
playlist, looks up each track's BPM / key / energy (ReccoBeats, GetSongBPM,
or your own overrides), orders the set (tempo flow, Camelot key, energy arc
tuned for house/party), and saves it as a new private playlist. Open it and
tap **Mix** once; Spotify does the beat-matched blending. AutoDJ never
touches Spotify audio (Spotify Developer Policy forbids analysing/mixing it).

**Owned-files mode (phase 2).** For MP3/FLAC/WAV you own, AutoDJ analyses
the audio itself (BPM, beat grid, key, energy) and renders real beat-matched
transitions: phrase-aligned 8-bar overlaps, tempo ramps, bass swap. Output
goes to 1-3 speakers at once with per-speaker delay, trim and drift correction.

## Setup (Windows)

    py -m pip install -e .[playback]
    set AUTODJ_SPOTIFY_CLIENT_ID=<client id>      # see below
    autodj spotify-login

Spotify app: https://developer.spotify.com/dashboard -> Create app ->
redirect URI `http://127.0.0.1:8888/callback`, Web API. (Personal tier needs
Premium; max 5 users.)

## Commands

    autodj spotify-plan <playlist link> --save "AutoDJ: Touse mix"
    autodj spotify-play <playlist link> --player app
    autodj plan  <music folder>
    autodj render <music folder> mix.wav --max-play 150
    autodj devices
    autodj capacity -d 5 -d 7           # add speakers one at a time, check dropouts
    autodj calibrate -d 5 -d 7 --mic 1  # measure per-speaker delays
    autodj play <music folder> -d 5 -d 7 --delay 0 --delay 120

## Layout

    autodj/sources/    local files, Spotify (import + save), matcher, Apple/SoundCloud stubs
    autodj/analysis/   own audio analysis, metadata feature providers, cache
    autodj/sequencer/  Camelot wheel, set planner (energy arcs, annealing)
    autodj/mixer/      beat-matched transition renderer (owned files)
    autodj/output/     multi-device output, calibration, capacity test, WAV
    autodj/player/     Spotify playback control (Soloist WebSocket / Web API)

## Known limits

* Multiple speakers only apply to owned-files mode. Spotify's sound comes out
  of the Spotify app; routing it would need system loopback capture.
* Rate changes shift pitch (turntable style); key lock via Rubber Band is next.
* Tempo detection is tuned for 70-180 BPM; very fast tracks (DnB) may read at 2/3.

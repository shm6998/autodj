"""AutoDJ desktop app (Tkinter, ships with Python, packaged into AutoDJ.exe).

Tabs:
  * Spotify  - log in, paste a playlist link, plan the set, save it to Spotify
  * Speakers - pick 1-3 output devices, set delay/trim, test for dropouts
  * My files - plan and play a beat-matched mix from a music folder you own
"""
from __future__ import annotations

import queue
import threading
import tkinter as tk
import traceback
import webbrowser
from tkinter import filedialog, messagebox, ttk

from . import config
from .service import (analyze_folder, import_spotify, make_plan, parse_bpm_range,
                      save_plan_to_spotify)

ARCS = ["party", "peak", "chill", "flat"]
APP_TITLE = "AutoDJ"


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("980x640")
        self.minsize(820, 520)
        self._events: queue.Queue = queue.Queue()
        self.plan = None
        self.local_plan = None
        self.stop_event: threading.Event | None = None
        style = ttk.Style(self)
        if "vista" in style.theme_names():
            style.theme_use("vista")
        style.configure("Big.TButton", padding=(12, 6))
        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=10, pady=(10, 0))
        self._build_spotify_tab(nb)
        self._build_speakers_tab(nb)
        self._build_files_tab(nb)
        self.status = tk.StringVar(value="Ready")
        ttk.Label(self, textvariable=self.status, anchor="w").pack(fill="x", padx=12, pady=6)
        self.after(100, self._pump)
        self._refresh_login_state()

    # ------------------------------------------------------------ plumbing
    def run_bg(self, label: str, fn, on_done=None):
        """Run fn() in a worker thread; deliver result to on_done on the UI thread."""
        self.status.set(label + "...")

        def work():
            try:
                res = fn()
                self._events.put(("done", on_done, res))
            except Exception as e:  # show errors instead of crashing
                self._events.put(("error", label, f"{e}\n\n{traceback.format_exc(limit=3)}"))

        threading.Thread(target=work, daemon=True).start()

    def log(self, msg: str):
        self._events.put(("log", None, msg))

    def _pump(self):
        try:
            while True:
                kind, a, b = self._events.get_nowait()
                if kind == "log":
                    self.log_box.insert("end", b + "\n")
                    self.log_box.see("end")
                elif kind == "done":
                    self.status.set("Ready")
                    if a:
                        a(b)
                elif kind == "error":
                    self.status.set(f"{a} failed")
                    messagebox.showerror(APP_TITLE, f"{a} failed:\n{b}")
        except queue.Empty:
            pass
        self.after(100, self._pump)

    # ------------------------------------------------------------ Spotify tab
    def _build_spotify_tab(self, nb):
        f = ttk.Frame(nb, padding=10)
        nb.add(f, text="  Spotify  ")
        top = ttk.Frame(f)
        top.pack(fill="x")
        self.login_lbl = ttk.Label(top, text="")
        self.login_lbl.pack(side="left")
        self.login_btn = ttk.Button(top, text="Log in to Spotify", command=self.on_login)
        self.login_btn.pack(side="right")
        ttk.Button(top, text="Settings", command=self.on_settings).pack(side="right", padx=6)

        row = ttk.Frame(f)
        row.pack(fill="x", pady=(10, 4))
        ttk.Label(row, text="Playlist link:").pack(side="left")
        self.pl_var = tk.StringVar(value=config.get("last_playlist", ""))
        ttk.Entry(row, textvariable=self.pl_var).pack(side="left", fill="x", expand=True, padx=6)

        opts = ttk.Frame(f)
        opts.pack(fill="x", pady=4)
        ttk.Label(opts, text="Vibe:").pack(side="left")
        self.arc_var = tk.StringVar(value=config.get("arc", "party"))
        ttk.Combobox(opts, textvariable=self.arc_var, values=ARCS, width=8, state="readonly").pack(side="left", padx=6)
        ttk.Label(opts, text="BPM range:").pack(side="left", padx=(12, 0))
        self.bpm_var = tk.StringVar(value=config.get("bpm_range", "118-134"))
        ttk.Entry(opts, textvariable=self.bpm_var, width=10).pack(side="left", padx=6)
        ttk.Label(opts, text="(blank = keep every track)", foreground="gray").pack(side="left")
        ttk.Button(opts, text="Plan my set", style="Big.TButton", command=self.on_plan).pack(side="right")

        cols = ("n", "track", "bpm", "key", "energy", "next")
        self.tree = ttk.Treeview(f, columns=cols, show="headings", height=14)
        for c, w, t in (("n", 40, "#"), ("track", 430, "Track"), ("bpm", 70, "BPM"),
                        ("key", 60, "Key"), ("energy", 70, "Energy"), ("next", 220, "Into next track")):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor="w" if c in ("track", "next") else "center")
        self.tree.pack(fill="both", expand=True, pady=6)

        bottom = ttk.Frame(f)
        bottom.pack(fill="x")
        self.summary = ttk.Label(bottom, text="")
        self.summary.pack(side="left")
        self.save_btn = ttk.Button(bottom, text="Save to Spotify", style="Big.TButton",
                                   command=self.on_save, state="disabled")
        self.save_btn.pack(side="right")
        self.open_btn = ttk.Button(bottom, text="Open in Spotify", command=self.on_open, state="disabled")
        self.open_btn.pack(side="right", padx=6)
        self.saved_url = None

        self.log_box = tk.Text(f, height=5, font=("Consolas", 9))
        self.log_box.pack(fill="x", pady=(6, 0))

    def _refresh_login_state(self):
        from .sources.spotify import SpotifyAuth
        auth = SpotifyAuth()
        if not auth.client_id:
            self.login_lbl.config(text="Add your Spotify Client ID in Settings first.")
        elif auth.logged_in:
            self.login_lbl.config(text="Connected to Spotify")
            self.login_btn.config(text="Log out")
        else:
            self.login_lbl.config(text="Not connected")
            self.login_btn.config(text="Log in to Spotify")

    def on_settings(self):
        from tkinter import simpledialog
        cur = config.get("spotify_client_id", "")
        val = simpledialog.askstring(APP_TITLE, "Spotify Client ID (from developer.spotify.com/dashboard):",
                                     initialvalue=cur, parent=self)
        if val is not None:
            config.set_value("spotify_client_id", val.strip())
            self._refresh_login_state()

    def on_login(self):
        from .sources.spotify import SpotifyAuth
        auth = SpotifyAuth()
        if auth.logged_in:
            auth.logout()
            self._refresh_login_state()
            return
        if not auth.client_id:
            self.on_settings()
            return
        self.run_bg("Waiting for Spotify login in your browser",
                    lambda: auth.login(open_browser=True), lambda _: self._refresh_login_state())

    def on_plan(self):
        ref = self.pl_var.get().strip()
        if not ref:
            messagebox.showinfo(APP_TITLE, "Paste a Spotify playlist link first.")
            return
        try:
            rng = parse_bpm_range(self.bpm_var.get())
        except ValueError:
            messagebox.showerror(APP_TITLE, "BPM range should look like 118-134")
            return
        config.set_value("last_playlist", ref)
        config.set_value("arc", self.arc_var.get())
        config.set_value("bpm_range", self.bpm_var.get())
        arc = self.arc_var.get()

        def work():
            name, tracks, missing = import_spotify(ref, None, self.log)
            if not tracks:
                raise RuntimeError("No tracks had tempo data.")
            return name, make_plan(tracks, arc, rng), missing

        self.run_bg("Planning your set", work, self._show_plan)

    def _show_plan(self, res):
        name, plan, missing = res
        self.plan, self.plan_name = plan, name
        self.tree.delete(*self.tree.get_children())
        for i, t in enumerate(plan.tracks):
            f = t.features
            nxt = ""
            if i < len(plan.transitions):
                tr = plan.transitions[i]
                nxt = f"{tr.tempo_change_pct:+.1f}% tempo, " + ("smooth key" if tr.harmonic <= 1 else
                                                               "key change" if tr.harmonic <= 2.5 else "key clash")
            self.tree.insert("", "end", values=(i + 1, t.label, f"{f.bpm:.0f}", f.camelot,
                                                f"{f.energy:.2f}", nxt))
        smooth = sum(abs(tr.tempo_change_pct) <= 4 for tr in plan.transitions)
        extra = f", {len(plan.left_out)} outside BPM range" if plan.left_out else ""
        miss = f", {len(missing)} without BPM data" if missing else ""
        self.summary.config(text=f"{len(plan.tracks)} tracks; {smooth}/{len(plan.transitions)} "
                                 f"transitions within 4% tempo{extra}{miss}")
        if missing:
            self.log("No BPM data for: " + "; ".join(t.label for t in missing))
        if plan.left_out:
            self.log("Left out (outside BPM range): " + "; ".join(t.label for t in plan.left_out))
        self.save_btn.config(state="normal")

    def on_save(self):
        if not self.plan:
            return
        name = f"AutoDJ: {self.plan_name}"
        self.run_bg("Saving to Spotify",
                    lambda: save_plan_to_spotify(self.plan, name, f"AutoDJ {self.arc_var.get()} set"),
                    self._saved)

    def _saved(self, url):
        self.saved_url = url
        self.open_btn.config(state="normal")
        self.log(f"Saved: {url}")
        messagebox.showinfo(APP_TITLE, "Saved to your Spotify.\n\nOpen the playlist and tap 'Mix' once, "
                                       "so Spotify blends each transition on the beat.")

    def on_open(self):
        if self.saved_url:
            webbrowser.open(self.saved_url.replace("https://open.spotify.com/", "spotify:").replace("/", ":"))

    # ------------------------------------------------------------ Speakers tab
    def _build_speakers_tab(self, nb):
        f = ttk.Frame(nb, padding=10)
        nb.add(f, text="  Speakers  ")
        ttk.Label(f, text="Pair your Bluetooth speakers in Windows first, then pick up to 3 here. "
                          "2 is the reliable number on a built-in Bluetooth radio.",
                  wraplength=900).pack(anchor="w")
        ttk.Label(f, text="Tip: if speakers stutter, put Wi-Fi on 5 GHz (Bluetooth shares the 2.4 GHz radio).",
                  foreground="gray").pack(anchor="w", pady=(2, 8))
        bar = ttk.Frame(f)
        bar.pack(fill="x")
        ttk.Button(bar, text="Refresh devices", command=self.refresh_devices).pack(side="left")
        ttk.Button(bar, text="Test speakers (dropouts)", command=self.on_capacity).pack(side="left", padx=6)
        ttk.Button(bar, text="Auto-sync with mic", command=self.on_calibrate).pack(side="left")
        ttk.Button(bar, text="Save", command=self.save_speakers).pack(side="right")
        self.dev_frame = ttk.Frame(f)
        self.dev_frame.pack(fill="both", expand=True, pady=8)
        self.dev_rows: list[dict] = []
        self.refresh_devices()

    def refresh_devices(self):
        for w in self.dev_frame.winfo_children():
            w.destroy()
        self.dev_rows = []
        try:
            from .output.devices import list_output_devices
            devs = [d for d in list_output_devices() if "WASAPI" in d["hostapi"]] or list_output_devices()
        except Exception as e:
            ttk.Label(self.dev_frame, text=f"Can't list audio devices: {e}").pack(anchor="w")
            return
        saved = {s["name"]: s for s in config.get("speakers", [])}
        hdr = ttk.Frame(self.dev_frame)
        hdr.pack(fill="x")
        for t, w in (("Use", 5), ("Device", 60), ("Delay ms", 10), ("Trim dB", 10)):
            ttk.Label(hdr, text=t, width=w).pack(side="left")
        for d in devs:
            s = saved.get(d["name"], {})
            r = ttk.Frame(self.dev_frame)
            r.pack(fill="x", pady=1)
            use = tk.BooleanVar(value=bool(s))
            delay = tk.DoubleVar(value=s.get("delay_ms", 0.0))
            trim = tk.DoubleVar(value=s.get("trim_db", 0.0))
            ttk.Checkbutton(r, variable=use, width=3).pack(side="left")
            label = d["name"] + ("   (Bluetooth)" if d["bluetooth_guess"] else "")
            ttk.Label(r, text=label, width=60).pack(side="left")
            ttk.Spinbox(r, from_=0, to=1000, increment=5, textvariable=delay, width=8).pack(side="left", padx=4)
            ttk.Spinbox(r, from_=-20, to=6, increment=0.5, textvariable=trim, width=8).pack(side="left", padx=4)
            self.dev_rows.append({"dev": d, "use": use, "delay": delay, "trim": trim})

    def selected_devices(self):
        from .output.devices import DeviceConfig
        out = []
        for r in self.dev_rows:
            if r["use"].get():
                out.append(DeviceConfig(device=r["dev"]["index"], name=r["dev"]["name"],
                                        delay_ms=float(r["delay"].get()), trim_db=float(r["trim"].get())))
        return out

    def save_speakers(self):
        config.set_value("speakers", [{"name": d.name, "delay_ms": d.delay_ms, "trim_db": d.trim_db}
                                      for d in self.selected_devices()])
        self.status.set("Speakers saved")

    def on_capacity(self):
        devs = self.selected_devices()
        if not devs:
            messagebox.showinfo(APP_TITLE, "Tick at least one speaker.")
            return
        from .output.devices import capacity_test

        def done(results):
            lines = [f"{r['speakers']} speaker(s): {'OK' if r['ok'] else 'DROPOUTS'}" for r in results]
            messagebox.showinfo(APP_TITLE, "You'll hear a quiet tone on each speaker in turn.\n\n" + "\n".join(lines))

        self.run_bg("Testing speakers (about 10 s each)", lambda: capacity_test(devs, seconds=10), done)

    def on_calibrate(self):
        devs = self.selected_devices()
        if len(devs) < 2:
            messagebox.showinfo(APP_TITLE, "Tick at least two speakers to sync them.")
            return
        if not messagebox.askokcancel(APP_TITLE, "Put your laptop near the speakers and keep the room quiet. "
                                                 "Each speaker will chirp once."):
            return
        from .output.devices import calibrate

        def done(delays):
            sel = [r for r in self.dev_rows if r["use"].get()]
            for r, d in zip(sel, delays):
                r["delay"].set(d)
            self.save_speakers()
            messagebox.showinfo(APP_TITLE, "Synced. Delays: " + ", ".join(f"{d:.0f} ms" for d in delays))

        self.run_bg("Measuring speaker delays", lambda: calibrate(devs), done)

    # ------------------------------------------------------------ My files tab
    def _build_files_tab(self, nb):
        f = ttk.Frame(nb, padding=10)
        nb.add(f, text="  My files  ")
        ttk.Label(f, text="For music you own (MP3/FLAC/WAV): AutoDJ mixes it itself, beat-matched, "
                          "and plays it on the speakers ticked in the Speakers tab.",
                  wraplength=900).pack(anchor="w")
        row = ttk.Frame(f)
        row.pack(fill="x", pady=8)
        self.folder_var = tk.StringVar(value=config.get("music_folder", ""))
        ttk.Entry(row, textvariable=self.folder_var).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="Browse...", command=self.pick_folder).pack(side="left", padx=6)
        ctl = ttk.Frame(f)
        ctl.pack(fill="x")
        ttk.Label(ctl, text="Minutes per track:").pack(side="left")
        self.maxplay_var = tk.DoubleVar(value=2.5)
        ttk.Spinbox(ctl, from_=1, to=8, increment=0.5, textvariable=self.maxplay_var, width=6).pack(side="left", padx=6)
        ttk.Button(ctl, text="Plan + play", style="Big.TButton", command=self.on_play_files).pack(side="left", padx=12)
        ttk.Button(ctl, text="Stop", command=self.on_stop).pack(side="left")
        self.now_playing = tk.StringVar(value="")
        ttk.Label(f, textvariable=self.now_playing, font=("Segoe UI", 12)).pack(anchor="w", pady=10)

    def pick_folder(self):
        d = filedialog.askdirectory()
        if d:
            self.folder_var.set(d)
            config.set_value("music_folder", d)

    def on_play_files(self):
        folder = self.folder_var.get().strip()
        devs = self.selected_devices()
        if not folder:
            messagebox.showinfo(APP_TITLE, "Pick your music folder first.")
            return
        if not devs:
            messagebox.showinfo(APP_TITLE, "Tick at least one speaker in the Speakers tab.")
            return
        self.stop_event = threading.Event()
        stop = self.stop_event
        arc, max_play = self.arc_var.get(), float(self.maxplay_var.get()) * 60

        def work():
            from .mixer.engine import MixConfig, MixEngine
            from .output.devices import MultiDeviceOutput
            tracks = analyze_folder(folder, self.log)
            plan = make_plan(tracks, arc)
            eng = MixEngine(MixConfig(max_play=max_play))
            blocks = eng.stream(plan, on_track=lambda t, s: self.now_playing.set(f"Now playing: {t.label}"))
            out = MultiDeviceOutput(devs)
            out.play(blocks, stop=stop)
            return out.stats()

        self.run_bg("Playing", work, lambda st: self.now_playing.set("Finished"))

    def on_stop(self):
        if self.stop_event:
            self.stop_event.set()


def main():
    App().mainloop()


if __name__ == "__main__":
    main()

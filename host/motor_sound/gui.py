import argparse
import csv
import json
import sys
import tkinter as tk
import tkinter.font as tkfont
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor
from collections import deque
from dataclasses import asdict, replace
from datetime import datetime
from pathlib import Path
from queue import Empty, Queue
from tkinter import filedialog, ttk

from .arrangement import MODES, Assignment, Route, arrange
from .analysis import Timeline, summarize
from .ai_ui import AiPanel
from .audio_ui import AudioPanel
from .diagnostics import EXPANSION_TEST_IDS, RATINGS, TEST_IDS
from .midi import read_midi
from .library import APP_VERSION, DATA, PORTABLE, SAMPLE_DIR, Library, SongSettings, atomic_write, song_info
from .library_ui import LibraryPanel
from .studio_ui import StudioPanel
from .studio_project import load_motor
from .player import Frame, limited_end
from .profiles import (PROFILE_PATH, ROLES, apply_observations, load_player_settings, load_profiles,
                       note_name, read_observations, save_profiles, sweep_points)
from .worker import Worker
from .vcm_ui import HddPanel

BG, PANEL, EDGE = "#111822", "#1b2634", "#344357"
INK, MUTED, AQUA, AMBER = "#ebf2fa", "#a6b8c9", "#48d6c1", "#f5b264"
COLORS = (AQUA, AMBER, "#aeb7ff", "#f38ab5")
ALL_TEST_IDS = TEST_IDS + EXPANSION_TEST_IDS
SAMPLES = {
    "01  ドレミファソラシド": "01_scale.mid",
    "02  2声の和音": "02_duet.mid",
    "03  上行・下行": "03_counter_motion.mid",
    "04  オリジナル曲": "04_original.mid",
    "05  テンポ変更": "05_tempo_changes.mid",
    "06  オクターブ補正": "06_octaves.mid",
    "07  3音以上の和音": "07_polyphony.mid",
    "08  長い音符": "08_long_note.mid",
    "09  四重奏": "09_quartet.mid",
    "10  4音和音": "10_four_voice_chords.mid",
    "11  5〜8音の和音": "11_polyphony_overflow.mid",
    "12  高密度4声": "12_four_channel_stress.mid",
    "13  モーター別音域": "13_motor_ranges.mid",
}

TESTS = (
    ("USB 通信・初期状態", "12 V OFF。両方 idle で発音しないことを確認。"),
    ("Motor 1・50 Hz", "12 V ON。Motor 1 だけが 2 秒作動し、停止することを確認。"),
    ("Motor 2・50 Hz", "12 V ON。Motor 2 だけが 2 秒作動し、停止することを確認。"),
    ("Motor 1・440 Hz", "12 V ON。Motor 1 だけが 1 秒作動し、停止することを確認。"),
    ("Motor 2・440 Hz", "12 V ON。Motor 2 だけが 1 秒作動し、停止することを確認。"),
    ("Motor 1・音階", "12 V ON。Motor 1 の8音を確認。"),
    ("Motor 2・音階", "12 V ON。Motor 2 の8音を確認。"),
    ("2台同期・262 / 330 Hz", "12 V ON。両方の発音と停止を確認。初回エッジ差は別途測定。"),
    ("2台独立音階", "12 V ON。一方の切り替え中に他方の音が続くことを確認。"),
    ("演奏中の STOP", "12 V ON。CLI が送る STOP 後、両方が idle になることを確認。"),
    ("ハートビート停止", "12 V ON。約 1 秒で両方停止し、TIMEOUT になることを確認。"),
    ("USB 切断", "発音後、5 秒以内に Pico の USB を抜く。停止を確認し、再接続後は T01 を個別実行。"),
    ("4ch 用 · M3 単音", "新規モーターの給電前確認後、M3 の 50 Hz・200 ms を確認。"),
    ("4ch 用 · M4 単音", "新規モーターの給電前確認後、M4 の 50 Hz・200 ms を確認。"),
    ("4ch 用 · M3 音階", "M3 の単音確認後、設定した範囲内の音階を試聴。"),
    ("4ch 用 · M4 音階", "M4 の単音確認後、設定した範囲内の音階を試聴。"),
)

PROFILE_FIELDS = (
    ("name", "表示名", str), ("direction", "DIR（0 / 1）", int),
    ("min_hz", "STEP 下限 Hz", float), ("max_hz", "STEP 上限 Hz", float),
    ("recommended_min_hz", "推奨下限 Hz", float), ("recommended_max_hz", "推奨上限 Hz", float),
    ("min_note", "MIDI 下限", int), ("max_note", "MIDI 上限", int),
    ("pitch_factor", "音程補正係数", float), ("octave_shift", "オクターブ補正", int),
    ("min_ms", "最短発音 ms", int), ("max_ms", "最大連続発音 ms", int),
    ("model", "モーター型番", str),
)


def stamp() -> str:
    return datetime.now().astimezone().strftime("%Y%m%d_%H%M%S_%f")


def timecode(microseconds: int) -> str:
    seconds, fraction = divmod(microseconds // 1000, 1000)
    minutes, seconds = divmod(seconds, 60)
    return f"{minutes:02}:{seconds:02}.{fraction // 100}"


def text_area(parent, height):
    return tk.Text(parent, height=height, bg=BG, fg=INK, relief="flat", padx=9, pady=5,
                   highlightthickness=1, highlightbackground=EDGE, wrap="word", state="disabled")


def append_text(widget, line):
    widget.configure(state="normal")
    widget.insert("end", str(line) + "\n")
    if int(widget.index("end-1c").split(".")[0]) > 350:
        widget.delete("1.0", "30.0")
    widget.see("end")
    widget.configure(state="disabled")


def style_window(root):
    root.configure(bg=BG)
    tkfont.nametofont("TkDefaultFont", root=root).configure(family="Segoe UI", size=10)
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", background=PANEL, foreground=INK, fieldbackground=BG, bordercolor=EDGE,
                    darkcolor=BG, lightcolor=PANEL, troughcolor=EDGE, selectbackground="#245a64")
    style.configure("Shell.TFrame", background=BG)
    style.configure("TFrame", background=PANEL)
    style.configure("TLabel", background=PANEL, foreground=INK)
    style.configure("Title.TLabel", background=BG, foreground=INK, font=("Segoe UI", 20, "bold"))
    style.configure("Mode.TLabel", background=BG, foreground=AQUA, font=("Segoe UI", 11, "bold"))
    style.configure("Error.TLabel", background=BG, foreground="#ffadad")
    style.configure("Muted.TLabel", foreground=MUTED)
    style.configure("Song.TLabel", font=("Segoe UI", 15, "bold"))
    style.configure("Card.TLabelframe", background=PANEL, bordercolor=EDGE, padding=8)
    style.configure("Card.TLabelframe.Label", background=PANEL, foreground=INK, font=("Segoe UI", 11, "bold"))
    style.configure("TNotebook", background=BG, borderwidth=0)
    style.configure("TNotebook.Tab", padding=(6, 5), background=BG)
    style.map("TNotebook.Tab", background=[("selected", PANEL)], foreground=[("selected", AQUA)])
    style.configure("Treeview", background=BG, fieldbackground=BG, foreground=INK, rowheight=24)
    style.map("Treeview", background=[("selected", "#245a64")], foreground=[("selected", INK)])
    style.configure("TButton", padding=(10, 5), background="#273649")
    style.map("TButton", background=[("active", EDGE)], foreground=[("disabled", "#8c9bae")])
    style.configure("Primary.TButton", background="#168273", foreground="white")
    style.map("Primary.TButton", background=[("active", "#1b9b88"), ("disabled", "#2b3c43")])
    style.configure("Stop.TButton", background="#9f3849", foreground="white", font=("Segoe UI", 10, "bold"))
    style.map("Stop.TButton", background=[("active", "#c24b5c")])
    style.map("TCombobox", fieldbackground=[("readonly", BG)], foreground=[("readonly", INK)])
    root.option_add("*TCombobox*Listbox.background", BG)
    root.option_add("*TCombobox*Listbox.foreground", INK)


class App:
    def __init__(self, root, *, preview=False, profile_path=PROFILE_PATH, worker=None):
        self.root, self.profile_path = root, profile_path
        self.format_time = timecode
        self.library = Library(profile_path.parent / "library.json")
        self.library_scan = ThreadPoolExecutor(max_workers=1, thread_name_prefix="midi-library")
        self.worker = worker or Worker()
        self.analysis = ThreadPoolExecutor(max_workers=1, thread_name_prefix="midi-analysis")
        self.results = Queue()
        self.compare_results = Queue()
        self.analysis_id = 0
        self.pending_analysis = False
        self.pending_path = None
        self.ready = self.closing = False
        self.connected = False
        self.channel_count = 4 if preview else 2
        self.song = self.arrangement = None
        self.song_key = None
        self.queue_token = None
        self.queue_paths = deque()
        self.recency_key = None
        self.comparison = None
        self.analysis_base = ""
        self.frame = Frame("idle", 0)
        self.timeline_lanes = {}
        self.last_draw = None
        self.sweep_observations = None
        self.sweep_output = None
        self.rating_token = None
        self.diagnostic_running = False
        self.test_active = None
        self.seek_drag = False
        self.logs = deque(maxlen=2000)
        profile_error = ""
        try:
            self.profiles = load_profiles(profile_path)
            saved = load_player_settings(profile_path)
            if not isinstance(saved, dict):
                saved = {}
        except (OSError, ValueError) as exc:
            profile_error = str(exc)
            from importlib.resources import as_file, files
            with as_file(files("motor_sound").joinpath("default_profiles.json")) as defaults:
                self.profiles = load_profiles(defaults)
            saved = {}
        enabled = self.library.data.get("enabled", [1, 2, 3])
        self.live_enabled = set(enabled)
        self.preview_enabled = set(enabled)
        self.profiles = tuple(replace(profile, enabled=profile.id in self.live_enabled) for profile in self.profiles)
        mode = saved.get("mode")
        self.mode = tk.StringVar(root, mode if mode in MODES else "AUTO")
        saved_order = saved.get("high_order", ())
        self.high_order = tk.StringVar(root, ",".join(map(str, saved_order)) if isinstance(saved_order, list) else "")
        self.motor_count_text = tk.StringVar(root)
        solo = saved.get("solo")
        self.solo = tk.StringVar(root, str(solo) if type(solo) is int and solo > 0 else "1")
        self.preview = tk.BooleanVar(root, preview)
        self.loop = tk.BooleanVar(root)
        self.connection = tk.StringVar(root, "未接続")
        self.banner = tk.StringVar(root)
        self.error = tk.StringVar(root)
        self.song_name = tk.StringVar(root, "MIDI ファイルを選択")
        self.song_stats = tk.StringVar(root, "ファイルを開くか、同梱サンプルから選択してください。")
        self.now_text = tk.StringVar(root, "00:00.0 / 00:00.0")
        self.tempo_text = tk.StringVar(root, "100%")
        self.play_label = tk.StringVar(root, "再生")
        self.pulse_limits = tk.StringVar(root)
        self.seek = tk.DoubleVar(root)
        self.speed = tk.DoubleVar(root, 100)
        self.sweep_feedback = tk.StringVar(root, "CSV に観察結果を保存できます。")
        self.sweep_rating = tk.StringVar(root, RATINGS[-1])
        self.sweep_notes = tk.StringVar(root)
        self.motor_cards = {}
        self.route_fields, self.mutes = {}, {}
        routes = saved.get("routes", ())
        if not isinstance(routes, (list, tuple)):
            routes = ()
        self.saved_routes = {route["motor"]: route for route in routes
                             if isinstance(route, dict) and type(route.get("motor")) is int}
        self.saved_mutes = saved.get("muted", ()) if isinstance(saved.get("muted", ()), list) else ()
        self.mutes.update({p.id: tk.BooleanVar(self.root, p.id in self.saved_mutes) for p in self.profiles})
        self.song_use = {p.id: tk.BooleanVar(root, True) for p in self.profiles}
        self.song_octave = tk.StringVar(root, "0")
        self.track_priority = tk.StringVar(root)
        self.song_memo = tk.StringVar(root)
        self.analysis_summary = tk.StringVar(root, "MIDI を開いて分析します。")
        self.zoom = tk.StringVar(root, "5秒")
        self.roll_view = tk.StringVar(root, "割り当て")
        self.roll_detail = tk.StringVar(root)
        self.roll_visible = {p.id: tk.BooleanVar(root, True) for p in self.profiles}
        self.original_roll = None

        root.title(f"Motor_Sound Player {APP_VERSION}")
        root.geometry(f"{min(1180, root.winfo_screenwidth() - 55)}x{min(870, root.winfo_screenheight() - 90)}")
        root.minsize(930, 620)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Escape>", lambda _: self.stop())
        style_window(root)
        shell = ttk.Frame(root, style="Shell.TFrame", padding=(18, 13))
        shell.pack(fill="both", expand=True)
        top = ttk.Frame(shell, style="Shell.TFrame")
        top.pack(fill="x", pady=(0, 5))
        ttk.Label(top, text="Motor_Sound Player", style="Title.TLabel").pack(side="left")
        ttk.Button(top, text="STOP  ·  Esc", style="Stop.TButton", command=self.stop).pack(side="right")
        ttk.Checkbutton(top, text="プレビュー", variable=self.preview,
                        command=self.change_mode).pack(side="right", padx=12)
        ttk.Label(top, textvariable=self.banner, style="Mode.TLabel").pack(side="right", padx=10)
        self.tabs = ttk.Notebook(shell)
        self.tabs.pack(fill="both", expand=True)
        self.home, self.library_tab, self.arrange_tab, motor_tab, self.diagnostics = (
            ttk.Frame(self.tabs, padding=8) for _ in range(5))
        self.tabs.add(self.home, text="プレーヤー")
        self.tabs.add(self.library_tab, text="楽曲ライブラリ")
        self.tabs.add(self.arrange_tab, text="編曲・トラック割り当て")
        self.tabs.add(motor_tab, text="モーター設定・スイープ")
        self.tabs.add(self.diagnostics, text="診断・ログ")
        audio_tab = ttk.Frame(self.tabs, padding=8)
        self.tabs.add(audio_tab, text="リアルタイム音声")
        self.motors = self.scroll_page(motor_tab)
        ttk.Label(shell, textvariable=self.error, style="Error.TLabel").pack(fill="x", pady=(5, 0))
        self.build_home()
        self.build_settings()
        self.build_analysis()
        self.build_diagnostics()
        try:
            self.new_song_defaults = self.collect_song_settings()
        except ValueError:
            self.new_song_defaults = SongSettings()
        self.library_panel = LibraryPanel(self, self.library_tab)
        self.audio_tabs = ttk.Notebook(audio_tab)
        self.audio_tabs.pack(fill="both", expand=True)
        fft_page, ai_page = (ttk.Frame(self.audio_tabs, padding=6) for _ in range(2))
        self.audio_tabs.add(fft_page, text="FFT リアルタイム")
        self.audio_tabs.add(ai_page, text="AI 遅延演奏 / OFFLINE")
        self.audio_panel = AudioPanel(self, fft_page, COLORS)
        self.ai_panel = AiPanel(self, ai_page, COLORS)
        studio_page = ttk.Frame(self.tabs, padding=8)
        self.tabs.add(studio_page, text="AI採譜・編曲")
        self.studio_panel = StudioPanel(self, studio_page, PANEL)
        hdd_page = ttk.Frame(self.tabs, padding=8)
        self.tabs.add(hdd_page, text="HDD制御")
        self.hdd = HddPanel(self, hdd_page, BG, INK, AQUA, AMBER)
        self.audio_tabs.bind("<<NotebookTabChanged>>", self.change_audio_tab)
        self.change_mode()
        if profile_error:
            self.show_error(profile_error)
        if self.library.warning:
            self.show_error(self.library.warning)
        self.root.after(25, self.process)

    def card(self, parent, title):
        return ttk.LabelFrame(parent, text=title, style="Card.TLabelframe")

    def scroll_page(self, parent):
        canvas = tk.Canvas(parent, background=PANEL, highlightthickness=0)
        bar = ttk.Scrollbar(parent, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        canvas.pack(fill="both", expand=True)
        page = ttk.Frame(canvas)
        window = canvas.create_window(0, 0, anchor="nw", window=page)
        canvas.bind("<Configure>", lambda event: canvas.itemconfigure(window, width=event.width))
        page.bind("<Configure>", lambda _: canvas.configure(scrollregion=canvas.bbox("all")))
        return page

    def build_home(self):
        connect = ttk.Frame(self.home, padding=(3, 2))
        connect.pack(fill="x", pady=(0, 5))
        ttk.Label(connect, text="USB").pack(side="left", padx=(0, 7))
        self.port = ttk.Combobox(connect, width=14)
        self.port.pack(side="left", padx=(0, 8))
        self.device_buttons = []
        for title, callback in (
            ("再検索", lambda: self.worker.submit("ports")),
            ("自動接続", lambda: self.connect(None)),
            ("手動接続", lambda: self.connect(self.port.get().strip())),
            ("切断", self.disconnect),
        ):
            button = ttk.Button(connect, text=title, command=callback)
            button.pack(side="left", padx=(0, 7))
            self.device_buttons.append(button)
        ttk.Label(connect, textvariable=self.connection, style="Muted.TLabel").pack(side="right")

        song = ttk.Frame(self.home, padding=(3, 2))
        song.pack(fill="x", pady=(0, 5))
        controls = ttk.Frame(song)
        controls.pack(fill="x")
        self.sample = ttk.Combobox(controls, values=tuple(SAMPLES), state="readonly", width=26)
        self.sample.set("サンプルを選択")
        self.sample.pack(side="right", padx=(8, 0))
        self.sample.bind("<<ComboboxSelected>>", lambda _: self.load(SAMPLE_DIR / SAMPLES[self.sample.get()]))
        ttk.Button(controls, text="MIDI を開く", command=self.choose_song).pack(side="right")
        ttk.Label(controls, textvariable=self.song_name, style="Song.TLabel").pack(side="left")
        ttk.Label(song, textvariable=self.song_stats, style="Muted.TLabel").pack(anchor="w", pady=(2, 0))

        transport = ttk.Frame(self.home, padding=(3, 2))
        transport.pack(fill="x", pady=(0, 5))
        bar = ttk.Frame(transport)
        bar.pack(fill="x")
        self.play_button = ttk.Button(bar, textvariable=self.play_label, style="Primary.TButton",
                                      command=self.play_or_pause, width=11)
        self.play_button.pack(side="left", padx=(0, 6))
        ttk.Button(bar, text="先頭へ", command=lambda: self.worker.submit("seek", 0)).pack(side="left")
        ttk.Button(bar, text="前の曲", command=lambda: self.adjacent_song(-1)).pack(side="left", padx=3)
        ttk.Button(bar, text="次の曲", command=lambda: self.adjacent_song(1)).pack(side="left")
        ttk.Label(bar, textvariable=self.now_text, font=("Consolas", 12)).pack(side="left", padx=(14, 0))
        ttk.Checkbutton(bar, text="ループ", variable=self.loop,
                        command=self.set_loop).pack(side="right")
        ttk.Label(bar, textvariable=self.tempo_text, width=17).pack(side="right", padx=(8, 12))
        tempo = ttk.Scale(bar, from_=50, to=200, variable=self.speed, length=130,
                          command=lambda value: self.tempo_text.set(f"{float(value):.0f}%"))
        tempo.pack(side="right")
        tempo.bind("<ButtonRelease-1>", self.change_speed)
        tempo.bind("<KeyRelease>", self.change_speed)
        ttk.Label(bar, text="テンポ").pack(side="right", padx=8)
        self.seek_bar = ttk.Scale(transport, from_=0, to=1, variable=self.seek)
        self.seek_bar.pack(fill="x", pady=(5, 0))
        self.seek_bar.bind("<ButtonPress-1>", lambda _: setattr(self, "seek_drag", True))
        self.seek_bar.bind("<ButtonRelease-1>", self.change_seek)
        self.seek_bar.bind("<KeyRelease>", self.change_seek)

        self.motor_strip = ttk.Frame(self.home)
        self.motor_strip.pack(fill="x", pady=(0, 5))
        ttk.Label(self.motor_strip, textvariable=self.motor_count_text, style="Muted.TLabel").pack(anchor="w")
        self.motor_grid = ttk.Frame(self.motor_strip)
        self.motor_grid.pack(fill="x")
        self.motor_grid.bind("<Configure>", lambda _: self.layout_motor_cards())
        self.rebuild_motor_cards()
        self.lower = ttk.Frame(self.home)
        self.lower.pack(fill="both", expand=True)
        self.lower.rowconfigure(0, weight=1)
        self.lower.columnconfigure(0, weight=3, uniform="dashboard")
        self.lower.columnconfigure(1, weight=2, uniform="dashboard")
        self.compact = None
        self.graph = self.card(self.lower, "ピアノロール · 補正後の音符")
        roll_tools = ttk.Frame(self.graph)
        roll_tools.pack(fill="x", pady=(0, 3))
        for variable, values in ((self.zoom, ("2秒", "5秒", "15秒", "全曲")),
                                 (self.roll_view, ("割り当て", "元音符と比較", "削減・スキップ"))):
            combo = ttk.Combobox(roll_tools, textvariable=variable, values=values, state="readonly", width=13)
            combo.pack(side="left", padx=(0, 4))
            combo.bind("<<ComboboxSelected>>", lambda _: self.draw(force=True))
        for i, (motor, flag) in enumerate(self.roll_visible.items()):
            tag = tk.Checkbutton(roll_tools, text=f"M{motor}", variable=flag, command=lambda: self.draw(force=True),
                                 bg=PANEL, fg=COLORS[i % len(COLORS)], selectcolor=BG,
                                 activebackground=PANEL, activeforeground=INK, highlightthickness=0, padx=0)
            tag.pack(side="left")
        self.roll = tk.Canvas(self.graph, height=108, bg=BG, highlightthickness=0)
        self.roll.pack(fill="both", expand=True)
        self.roll.bind("<Configure>", lambda _: self.draw(force=True))
        self.pulse_label = ttk.Label(self.graph, textvariable=self.pulse_limits, style="Muted.TLabel")
        ttk.Label(self.graph, textvariable=self.roll_detail, style="Muted.TLabel").pack(fill="x")
        self.log_panel = self.card(self.lower, "ログ")
        self.log_export = ttk.Button(self.log_panel, text="エクスポート", command=self.export_logs)
        self.log_box = text_area(self.log_panel, 2)
        self.log_box.configure(width=20)
        self.home.bind("<Configure>", self.reflow)
        self.reflow()

    def reflow(self, _=None):
        compact = self.root.winfo_height() < (900 if self.channel_count > 2 else 805)
        if self.compact == compact:
            return
        self.compact = compact
        self.log_export.pack_forget()
        self.log_box.pack_forget()
        if compact:
            self.graph.grid(row=0, column=0, columnspan=2, sticky="nsew", padx=0, pady=0)
            self.log_panel.grid_remove()
        else:
            self.graph.grid(row=0, column=0, columnspan=2, sticky="nsew", padx=0, pady=(0, 8))
            self.log_panel.grid(row=1, column=0, columnspan=2, sticky="ew")
            self.log_export.pack(side="right", padx=(10, 0))
            self.log_box.pack(fill="x")

    def rebuild_motor_cards(self):
        self.motor_columns = None
        for widget in self.motor_grid.winfo_children():
            widget.destroy()
        self.motor_cards.clear()
        for profile in self.active_profiles():
            card = self.card(self.motor_grid, f"{profile.name} · CH {profile.id}"
                             f"  |  {profile.recommended_min_hz:.0f}–{profile.recommended_max_hz:.0f} Hz 推奨")
            var = tk.StringVar(self.root, "停止中")
            if profile.id not in self.mutes:
                self.mutes[profile.id] = tk.BooleanVar(self.root, profile.id in self.saved_mutes)
            toggles = ttk.Frame(card)
            toggles.pack(side="right", anchor="n")
            enabled = tk.BooleanVar(self.root, profile.enabled)
            ttk.Checkbutton(toggles, text="有効", variable=enabled,
                            command=lambda i=profile.id, v=enabled: self.toggle_motor(i, v.get())).pack(anchor="w")
            ttk.Checkbutton(toggles, text="ミュート", variable=self.mutes[profile.id],
                            command=self.change_mute).pack(anchor="w")
            ttk.Label(card, textvariable=var, justify="left",
                      style="TLabel" if profile.enabled else "Muted.TLabel").pack(side="left", anchor="w")
            self.motor_cards[profile.id] = var
        self.layout_motor_cards()

    def layout_motor_cards(self):
        columns = 4 if self.motor_grid.winfo_width() >= 1240 else 2
        if columns == self.motor_columns:
            return
        self.motor_columns = columns
        for i in range(4):
            self.motor_grid.columnconfigure(i, weight=int(i < columns), uniform="motors" if i < columns else "")
        for i, card in enumerate(self.motor_grid.winfo_children()):
            card.grid(row=i // columns, column=i % columns, padx=(0, 6), pady=(0, 3), sticky="nsew")

    def toggle_motor(self, motor, value):
        if self.audio_busy:
            self.stop()
        self.profiles = tuple(replace(p, enabled=value) if p.id == motor else p for p in self.profiles)
        self.persist_enabled()
        if self.profile().id == motor:
            self.enabled.set(value)
        self.rebuild_motor_cards()
        self.rebuild_arrangement()

    def change_mute(self):
        if self.audio_busy:
            self.stop()
        self.rebuild_arrangement()

    def build_settings(self):
        self.motors.columnconfigure((0, 1), weight=1, uniform="settings")
        edit = self.card(self.motors, "モータープロファイル")
        edit.grid(row=0, column=0, sticky="nsew", padx=(0, 9), pady=(0, 8))
        self.profile_id = tk.StringVar(self.root, str(self.profiles[0].id))
        selector = ttk.Combobox(edit, state="readonly", textvariable=self.profile_id,
                                values=[profile.id for profile in self.profiles], width=6)
        selector.grid(row=0, column=0, sticky="w", pady=(0, 8))
        selector.bind("<<ComboboxSelected>>", lambda _: self.load_profile_editor())
        self.enabled = tk.BooleanVar(self.root)
        ttk.Checkbutton(edit, text="有効", variable=self.enabled).grid(row=0, column=1, sticky="w")
        self.profile_vars = {}
        for i, (key, title, _) in enumerate(PROFILE_FIELDS):
            row, col = 1 + i // 2, (i % 2) * 2
            var = tk.StringVar(self.root)
            self.profile_vars[key] = var
            ttk.Label(edit, text=title).grid(row=row, column=col, sticky="w", padx=(0, 6), pady=3)
            ttk.Entry(edit, textvariable=var, width=13).grid(row=row, column=col + 1, sticky="ew", padx=(0, 10))
        self.avoid = tk.StringVar(self.root)
        self.role = tk.StringVar(self.root)
        ttk.Label(edit, text="苦手な帯域 Hz").grid(row=8, column=0, sticky="w")
        ttk.Entry(edit, textvariable=self.avoid, width=13).grid(row=8, column=1, sticky="ew", padx=(0, 10))
        ttk.Label(edit, text="用途").grid(row=8, column=2, sticky="w")
        ttk.Combobox(edit, textvariable=self.role, values=ROLES,
                     state="readonly", width=12).grid(row=8, column=3, sticky="ew")
        self.measured = tk.StringVar(self.root)
        ttk.Label(edit, textvariable=self.measured, style="Muted.TLabel").grid(row=9, columnspan=4, sticky="w", pady=5)
        ttk.Button(edit, text="設定を適用して保存", style="Primary.TButton",
                   command=self.apply_settings).grid(row=10, columnspan=4, sticky="w", pady=(5, 0))
        ttk.Button(edit, text="旧設定を取り込む", command=self.import_profiles).grid(row=11, columnspan=4, sticky="w", pady=4)

        self.arrangement_page = self.scroll_page(self.arrange_tab)
        routing = self.card(self.arrangement_page, "割り当て")
        routing.pack(fill="x", pady=(0, 6))
        ttk.Label(routing, text="モード").grid(row=0, column=0, sticky="w")
        mode_select = ttk.Combobox(routing, textvariable=self.mode, values=MODES, state="readonly", width=14)
        mode_select.grid(row=0, column=1, sticky="w", padx=8)
        mode_select.bind("<<ComboboxSelected>>", lambda _: self.rebuild_arrangement())
        ttk.Label(routing, text="SOLO").grid(row=0, column=2, sticky="w")
        solo = ttk.Combobox(routing, textvariable=self.solo, values=[p.id for p in self.profiles],
                            state="readonly", width=6)
        solo.grid(row=0, column=3, sticky="w")
        solo.bind("<<ComboboxSelected>>", lambda _: self.rebuild_arrangement())
        for i, profile in enumerate(self.profiles, 1):
            route = self.saved_routes.get(profile.id, {})
            track = tk.StringVar(self.root, str(route.get("track") or ""))
            channel = tk.StringVar(self.root, str(route.get("channel") or ""))
            self.route_fields[profile.id] = track, channel
            ttk.Label(routing, text=f"CH {profile.id}  トラック").grid(row=i, column=0, sticky="w", pady=4)
            track_entry = ttk.Entry(routing, textvariable=track, width=8)
            track_entry.grid(row=i, column=1, sticky="w", padx=8)
            ttk.Label(routing, text="MIDI ch").grid(row=i, column=2, sticky="w")
            channel_entry = ttk.Entry(routing, textvariable=channel, width=8)
            channel_entry.grid(row=i, column=3)
            for entry in (track_entry, channel_entry):
                entry.bind("<Return>", lambda _: self.rebuild_arrangement())
        ttk.Label(routing, text="TRACK 指定は1始まり。空欄はすべて。", style="Muted.TLabel").grid(
            row=len(self.profiles) + 1, columnspan=4, sticky="w", pady=5)
        ttk.Label(routing, text="高→低の CH 順（例 1,3,2,4）").grid(row=len(self.profiles) + 2, columnspan=2, sticky="w")
        order_entry = ttk.Entry(routing, textvariable=self.high_order, width=12)
        order_entry.grid(row=len(self.profiles) + 2, column=2, columnspan=2, sticky="w")
        order_entry.bind("<Return>", lambda _: self.rebuild_arrangement())
        track_count = len(self.profiles)
        ttk.Label(routing, text="曲で使用").grid(row=0, column=4, padx=10)
        for i, profile in enumerate(self.profiles, 1):
            ttk.Checkbutton(routing, text=f"M{profile.id}", variable=self.song_use[profile.id],
                            command=self.rebuild_arrangement).grid(row=i, column=4, padx=10, sticky="w")
        for row, title, var in ((1, "曲のオクターブ", self.song_octave),
                                (2, "優先トラック順", self.track_priority),
                                (3, "曲のメモ", self.song_memo)):
            ttk.Label(routing, text=title).grid(row=row, column=5, padx=4, sticky="w")
            entry = ttk.Entry(routing, textvariable=var, width=20)
            entry.grid(row=row, column=6, sticky="ew")
            if row != 3:
                entry.bind("<Return>", lambda _: self.rebuild_arrangement())
        ttk.Button(routing, text="編曲を適用して保存", command=self.save_song_settings,
                   style="Primary.TButton").grid(row=track_count, column=5, columnspan=2, sticky="w")

        scan = self.card(self.motors, "発音試聴・周波数スイープ")
        scan.grid(row=0, column=1, rowspan=2, sticky="nsew")
        fields = (("start", "開始 Hz", "262"), ("end", "終了 Hz", "988"), ("step", "刻み Hz", "25"),
                  ("ms", "発音 ms", "1000"), ("rest", "休止 ms", "1000"), ("single", "単音 Hz", "440"))
        self.scan_vars = {}
        for i, (key, label, default) in enumerate(fields):
            row, col = i // 2, (i % 2) * 2
            self.scan_vars[key] = tk.StringVar(self.root, default)
            ttk.Label(scan, text=label).grid(row=row, column=col, sticky="w", pady=4)
            ttk.Entry(scan, textvariable=self.scan_vars[key], width=9).grid(
                row=row, column=col + 1, sticky="w", padx=6)
        self.half_steps = tk.BooleanVar(self.root)
        self.rated = tk.BooleanVar(self.root, True)
        ttk.Checkbutton(scan, text="半音刻み", variable=self.half_steps).grid(row=3, column=0, columnspan=2, sticky="w")
        ttk.Checkbutton(scan, text="各発音を評価", variable=self.rated).grid(row=3, column=2, columnspan=2, sticky="w")
        buttons = ttk.Frame(scan)
        buttons.grid(row=4, columnspan=4, sticky="w", pady=8)
        self.scan_buttons = [
            ttk.Button(buttons, text="単音試聴", command=lambda: self.run_sweep(single=True)),
            ttk.Button(buttons, text="スイープ開始", command=self.run_sweep),
            ttk.Button(buttons, text="音階試聴", command=self.audition_scale),
        ]
        for button in self.scan_buttons:
            button.pack(side="left", padx=(0, 6))
        ttk.Button(buttons, text="停止", style="Stop.TButton", command=self.stop).pack(side="left", padx=4)
        ttk.Label(scan, textvariable=self.sweep_feedback, wraplength=390, justify="left").grid(
            row=5, columnspan=4, sticky="w", pady=4)
        ttk.Combobox(scan, textvariable=self.sweep_rating, values=RATINGS, state="readonly",
                     width=12).grid(row=6, columnspan=2, sticky="w")
        notes = ttk.Entry(scan, textvariable=self.sweep_notes, width=18)
        notes.grid(row=6, column=2, columnspan=2, sticky="ew")
        notes.bind("<Return>", lambda _: self.record_rating())
        self.rate_button = ttk.Button(scan, text="評価を記録して次へ", command=self.record_rating,
                                      style="Primary.TButton", state="disabled")
        self.rate_button.grid(row=7, columnspan=4, sticky="w", pady=8)
        ttk.Separator(scan).grid(row=8, columnspan=4, sticky="ew", pady=9)
        ttk.Button(scan, text="評価 CSV を開く", command=self.import_sweep).grid(row=9, columnspan=2, sticky="w")
        ttk.Button(scan, text="推奨音域に反映", command=self.apply_sweep).grid(
            row=9, column=2, columnspan=2, sticky="e")
        self.load_profile_editor()

    def build_analysis(self):
        section = self.card(self.arrangement_page, "演奏適合性")
        section.pack(fill="x", pady=(0, 6))
        ttk.Label(section, textvariable=self.analysis_summary, justify="left", wraplength=830).pack(anchor="w")
        commands = ttk.Frame(section)
        commands.pack(fill="x", pady=(4, 0))
        ttk.Button(commands, text="仮想1〜4台を比較", command=self.compare_configurations).pack(side="left")
        ttk.Button(commands, text="分析 CSV を保存", command=self.export_analysis).pack(side="left", padx=6)
        matrix = ttk.Frame(self.arrangement_page)
        matrix.pack(fill="both", expand=True)
        columns = ("番号", "トラック", "MIDI ch", "楽器", "音域", "音符", "平均", "モーター", "採用", "削減", "対象外")
        self.track_table = ttk.Treeview(matrix, columns=columns, show="headings", height=7)
        for name, width in zip(columns, (45, 130, 63, 160, 75, 55, 55, 76, 55, 55, 65)):
            self.track_table.heading(name, text=name)
            self.track_table.column(name, width=width, minwidth=40)
        ybar = ttk.Scrollbar(matrix, orient="vertical", command=self.track_table.yview)
        xbar = ttk.Scrollbar(matrix, orient="horizontal", command=self.track_table.xview)
        self.track_table.configure(yscrollcommand=ybar.set, xscrollcommand=xbar.set)
        xbar.pack(side="bottom", fill="x")
        ybar.pack(side="right", fill="y")
        self.track_table.pack(fill="both", expand=True)

    def export_analysis(self):
        if self.comparison is None:
            self.show_error("MIDI を読み込んで分析してください。")
            return
        path = filedialog.asksaveasfilename(defaultextension=".csv", initialfile="arrangement.csv")
        if path:
            try:
                window, peak, usage, rows, comparisons = self.comparison
                with Path(path).open("w", newline="", encoding="utf-8-sig") as stream:
                    writer = csv.writer(stream)
                    writer.writerow(self.track_table["columns"])
                    writer.writerows(rows)
                    writer.writerow(())
                    writer.writerow(("元音符", "採用", "補正", "削減", "音域外", "打楽器",
                                     "長音上限（区間）", "最大同時音", "演奏時間 ms"))
                    counts = self.arrangement.counts
                    writer.writerow((counts.original, counts.adopted, counts.folded, counts.polyphony,
                                     counts.out_of_range, counts.percussion, window.truncated, peak, window.total_ms))
                    writer.writerow(("モーター", "発音時間 ms"))
                    writer.writerows(sorted(usage.items()))
                    if comparisons:
                        writer.writerow(("仮想台数", "採用", "最大同時音"))
                        writer.writerows(comparisons)
            except OSError as exc:
                self.show_error(str(exc))

    def compare_configurations(self):
        if not self.song or self.pending_analysis:
            self.show_error("MIDI を読み込んでから比較してください。")
            return
        if self.song.studio:
            self.tabs.select(6)
            self.studio_panel.message("専用 MIDI の台数比較は元の Studio プロジェクトを開いて再編曲してください")
            return
        try:
            settings = self.collect_song_settings()
            options = self.options()
        except ValueError as exc:
            self.show_error(str(exc))
            return
        token, song, candidates = self.analysis_id, self.song, self.profiles

        def compare():
            try:
                rows = []
                for count in range(1, 5):
                    virtual = tuple(replace(p, enabled=p.id <= count) for p in candidates)
                    result = arrange(song, virtual, options)
                    _, peak, _, _ = summarize(song, result, settings.rate)
                    rows.append((count, result.counts.adopted, peak))
                self.compare_results.put((token, rows, None))
            except ValueError as exc:
                self.compare_results.put((token, None, str(exc)))

        self.analysis.submit(compare)

    def build_diagnostics(self):
        card = self.card(self.diagnostics, "Phase 1 回帰試験 · 個別実行")
        card.pack(fill="x")
        self.test = ttk.Combobox(card, values=ALL_TEST_IDS, state="readonly", width=7)
        self.test.set("T01")
        self.test.grid(row=0, column=0, padx=(0, 8), sticky="w")
        self.test_description = tk.StringVar(self.root)
        self.test.bind("<<ComboboxSelected>>", lambda _: self.describe_test())
        ttk.Label(card, textvariable=self.test_description, wraplength=720).grid(row=0, column=1, sticky="w")
        self.test_button = ttk.Button(card, text="この試験を開始", style="Primary.TButton",
                                      command=self.start_diagnostic)
        self.test_button.grid(row=1, column=0, columnspan=2, sticky="w", pady=9)
        ttk.Button(card, text="停止", style="Stop.TButton", command=self.stop).grid(row=1, column=1, sticky="e")
        self.diagnostic_box = text_area(self.diagnostics, 16)
        self.diagnostic_box.pack(fill="both", expand=True, pady=10)
        ttk.Label(self.diagnostics, text="接続・演奏ログ", style="Muted.TLabel").pack(anchor="w")
        self.event_log_box = text_area(self.diagnostics, 4)
        self.event_log_box.pack(fill="x", pady=(2, 8))
        footer = ttk.Frame(self.diagnostics)
        footer.pack(fill="x")
        self.test_rating = ttk.Combobox(footer, values=("未評価", "PASS", "FAIL"), state="readonly", width=8)
        self.test_rating.set("未評価")
        self.test_rating.pack(side="left")
        self.test_notes = ttk.Entry(footer, width=45)
        self.test_notes.pack(side="left", padx=8)
        ttk.Button(footer, text="観察結果を記録", command=self.persist_diagnostic).pack(side="left")
        ttk.Button(footer, text="通信ログをエクスポート", command=self.export_logs).pack(side="right")
        self.describe_test()

    def append_log(self, line):
        item = f"{datetime.now().strftime('%H:%M:%S')}  {line}"
        self.logs.append(item)
        append_text(self.log_box, item)
        append_text(self.event_log_box, item)
        if line.startswith(("H1 ", "異常", "STOP", "切断")):
            append_text(self.hdd.log_box, item)

    def show_error(self, line):
        self.error.set(line)
        self.append_log(line)

    def export_logs(self, path=None):
        if path is None:
            path = filedialog.asksaveasfilename(defaultextension=".log", initialfile=f"motor_sound_{stamp()}.log")
        if path:
            try:
                Path(path).write_text("\n".join(self.logs) + "\n", encoding="utf-8")
            except OSError as exc:
                self.show_error(str(exc))

    def connect(self, port):
        if port == "":
            self.show_error("COM ポートを一覧から選ぶか、COM 番号を入力してください。")
            return
        self.error.set("")
        self.stop()
        self.connection.set("識別中…")
        self.worker.submit("connect", port)

    def change_mode(self):
        self.hdd.reset()
        if self.audio_panel.busy:
            self.audio_panel.stop("プレビュー設定の変更により停止")
        if self.ai_panel.busy:
            self.ai_panel.stop("プレビュー設定の変更により停止")
        preview = self.preview.get()
        enabled = self.preview_enabled if preview else self.live_enabled
        self.profiles = tuple(replace(p, enabled=p.id in enabled) for p in self.profiles)
        self.load_profile_editor()
        self.error.set("")
        self.banner.set("プレビュー · 実機出力なし" if preview else "実機モード · USB CDC")
        self.connection.set("シリアル無効" if preview else "未接続")
        self.connected = False
        self.cancel_playlist()
        self.finish_sweep("モード変更により停止")
        self.worker.submit("mode", preview)
        if not preview:
            self.worker.submit("ports")
        for button in self.device_buttons:
            button.configure(state="disabled" if preview else "normal")
        self.port.configure(state="disabled" if preview else "normal")
        channels = 4 if preview else 2
        if channels != self.channel_count:
            self.set_channel_count(channels)
        else:
            self.rebuild_motor_cards()
        self.hdd.refresh()
        self.refresh_controls()

    def set_channel_count(self, channels):
        self.channel_count = channels
        self.rebuild_motor_cards()
        self.reflow()
        self.rebuild_arrangement()

    def active_profiles(self):
        return tuple(profile for profile in self.profiles if profile.id <= self.channel_count)

    def options(self):
        settings = self.collect_song_settings()
        return Assignment(settings.mode, tuple(Route(*route) for route in settings.routes), settings.solo,
                          frozenset(settings.muted), settings.high_order, settings.octave, settings.priority)

    def collect_song_settings(self):
        routes = []
        for motor, (track, channel) in self.route_fields.items():
            number = int(track.get()) if track.get().strip() else None
            midi_channel = int(channel.get()) if channel.get().strip() else None
            if (number is not None and number < 1) or (midi_channel is not None and not 1 <= midi_channel <= 16):
                raise ValueError("トラックは1以上、MIDI チャンネルは1–16です。")
            routes.append((motor, number, midi_channel))
        order = tuple(int(item.strip()) for item in self.high_order.get().split(",") if item.strip())
        priority = tuple(int(item.strip()) for item in self.track_priority.get().split(",") if item.strip())
        return SongSettings.from_json(dict(mode=self.mode.get(), routes=routes, solo=int(self.solo.get()),
            muted=[i for i, flag in self.mutes.items() if flag.get()], high_order=order,
            rate=round(self.speed.get()), octave=int(self.song_octave.get()), priority=priority,
            motors=[i for i, flag in self.song_use.items() if flag.get()], memo=self.song_memo.get()))

    def restore_song_settings(self, settings):
        self.mode.set(settings.mode)
        self.solo.set(str(settings.solo))
        self.high_order.set(",".join(map(str, settings.high_order)))
        self.speed.set(settings.rate)
        self.song_octave.set(str(settings.octave))
        self.track_priority.set(",".join(map(str, settings.priority)))
        self.song_memo.set(settings.memo)
        routes = {motor: (track, channel) for motor, track, channel in settings.routes}
        for i, (track, channel) in self.route_fields.items():
            number, midi_channel = routes.get(i, (None, None))
            track.set(number or "")
            channel.set(midi_channel or "")
            self.song_use[i].set(i in settings.motors)
            self.mutes[i].set(i in settings.muted)

    def save_song_settings(self):
        if self.song_key is None:
            self.show_error("保存する曲を開いてください。")
            return
        try:
            settings = self.collect_song_settings()
            self.library.songs[self.song_key]["settings"] = asdict(settings)
            self.library.save()
            self.rebuild_arrangement()
        except (ValueError, OSError) as exc:
            self.show_error(str(exc))

    def choose_song(self):
        path = filedialog.askopenfilename(filetypes=[("MIDI", "*.mid *.midi"), ("すべて", "*.*")])
        if path:
            self.load(Path(path))

    def load(self, path: Path):
        self.cancel_playlist()
        self.request_analysis(path)

    def rebuild_arrangement(self):
        if self.song or self.pending_path is not None:
            self.cancel_playlist()
            self.request_analysis(self.pending_path, restore=False)

    def request_analysis(self, path, *, autoplay=None, restore=True):
        if self.audio_busy:
            if restore:
                self.show_error("MIDI を開く前に音声・HDD 診断を STOP してください。")
            return
        self.worker.submit("stop")
        self.finish_sweep("曲の編曲により停止")
        self.recency_key = None
        self.analysis_id += 1
        self.error.set("")
        try:
            key = self.library.find(path) if path else self.song_key
            if path and restore:
                self.restore_song_settings(self.library.settings(key) if key else self.new_song_defaults)
            settings = self.collect_song_settings()
            options = self.options()
        except (ValueError, TypeError, OSError) as exc:
            self.pending_analysis = False
            self.pending_path = None
            self.ready = False
            self.cancel_playlist()
            self.refresh_controls()
            self.show_error(str(exc))
            return
        token = self.analysis_id
        known_song, profiles = self.song, self.active_profiles()
        studio_path = path or (self.library.path_for(self.song_key) if self.song_key else None)
        self.pending_analysis = True
        self.pending_path = path
        self.refresh_controls()
        self.song_stats.set("MIDI を解析中…")

        def analyze():
            try:
                song = read_midi(path) if path else known_song
                used = tuple(replace(p, enabled=p.enabled and p.id in settings.motors) for p in profiles)
                if song.studio:
                    allowed = tuple(p for p in used if p.id not in options.muted)
                    arrangement = load_motor(studio_path, song, allowed)
                else:
                    arrangement = arrange(song, used, options)
                window, peak, usage, rows = summarize(song, arrangement, settings.rate)
                lanes = {p.id: Timeline([tone for tone in arrangement.tones if tone.motor == p.id],
                                        lambda tone: tone.end_us) for p in used}
                dropped = [n for n in song.notes if arrangement.outcomes.get(n.id) not in ("adopted", "folded")]
                original = (Timeline(song.notes, lambda n: n.end_us), Timeline(dropped, lambda n: n.end_us))
                self.results.put((token, (path, song, song_info(song) if path else None, arrangement, used, settings.rate, lanes,
                                          original, (window, peak, usage, rows, []), autoplay), None))
            except (OSError, ValueError, TypeError) as exc:
                self.results.put((token, None, str(exc)))

        self.analysis.submit(analyze)

    def ready_song(self, path, song, info, arrangement, profiles, rate, lanes, original, report, autoplay):
        self.song, self.arrangement = song, arrangement
        self.tempo_positions = tuple(tempo.start_us for tempo in song.tempos)
        self.roll_detail.set("")
        if path:
            resolved = path.resolve()
            title = song.tracks[0] if song.tracks else ""
            self.song_key = self.library.register(resolved, title if title not in ("", "Tempo", "Track 1")
                                                  else resolved.stem, info)
            self.library_panel.save()
        self.song_name.set(song.name if len(song.name) <= 48 else song.name[:45] + "…")
        stats = arrangement.counts
        bpm = 60_000_000 / song.tempos[0].us_per_beat
        details = f"{timecode(song.duration_us)}  |  {len(song.tracks)} トラック  ·  {len(song.channels)} ch  |  {bpm:.1f} BPM"
        if len(song.tempos) > 1:
            details += f"（テンポ変更 {len(song.tempos) - 1}）"
        counts = (f"音符 {stats.original}  ·  採用 {stats.adopted}  ·  補正 {stats.folded}  ·  "
                  f"同時発音による削減 {stats.polyphony}  ·  音域外 {stats.out_of_range}  ·  "
                  f"対象外 {stats.filtered} / 打楽器 {stats.percussion}")
        if song.unpaired:
            counts += f"  ·  対応なし音符 {song.unpaired}"
        self.song_stats.set(details + "\n" + counts)
        self.seek_bar.configure(to=max(0.001, song.duration_us / 1e6))
        self.timeline_lanes, self.original_roll, self.comparison = lanes, original, report
        window, peak, usage, rows, _ = report
        percent = lambda n: f"{100 * n / max(1, stats.original):.1f}%"
        motor_use = " · ".join(f"M{p.id} {100 * usage.get(p.id, 0) / window.total_ms:.1f}%" for p in profiles)
        self.analysis_base = (
            f"{counts}\n採用率 {percent(stats.adopted)} · 削減率 {percent(stats.polyphony)}（分母は元音符数）"
            f"\n長音打ち切り {window.truncated}区間 · 最大 {peak}音 · 演奏 {timecode(window.total_ms * 1000)}"
            f"\n発音時間率  {motor_use}")
        self.analysis_summary.set(self.analysis_base)
        self.track_table.delete(*self.track_table.get_children())
        for row in rows:
            self.track_table.insert("", "end", values=row)
        self.ready = bool(arrangement.tones)
        self.worker.submit("load", arrangement, song.duration_us, profiles, rate, song.name)
        self.frame = Frame("idle", 0)
        self.draw(force=True)
        self.refresh_controls()
        if not self.ready:
            self.cancel_playlist()
            self.show_error("現在のモーター設定で再生できる音符がありません。")
        elif autoplay is not None and self.queue_token is autoplay and (self.preview.get() or self.connected):
            self.submit_play(autoplay)

    def play_or_pause(self):
        self.error.set("")
        if self.frame.state in ("playing", "buffering"):
            self.worker.submit("pause")
        elif self.ready and not self.pending_analysis and not self.diagnostic_running:
            self.submit_play(self.queue_token)

    def submit_play(self, token):
        if self.audio_busy:
            return
        self.recency_key = self.song_key
        self.worker.submit("play", token)

    def set_loop(self):
        self.worker.submit("loop", self.loop.get() and self.queue_token is None)

    def start_playlist(self, keys):
        if self.audio_busy or not keys or self.diagnostic_running or not (self.preview.get() or self.connected):
            self.show_error("曲を登録し、プレビューか実機接続を選んでください。")
            return
        self.stop()
        self.queue_token = object()
        self.queue_paths = deque(keys)
        self.set_loop()
        self.tabs.select(self.home)
        self.advance_playlist(self.queue_token)

    def advance_playlist(self, token):
        if token is not self.queue_token:
            return
        if not self.queue_paths:
            self.cancel_playlist()
            self.append_log("プレイリスト終了")
            return
        key = self.queue_paths.popleft()
        if key not in self.library.songs or not self.library.path_for(key).is_file():
            self.cancel_playlist()
            self.show_error("プレイリストの曲が見つかりません。ライブラリで所在を再指定してください。")
            return
        self.request_analysis(self.library.path_for(key), autoplay=token)

    def cancel_playlist(self):
        if self.queue_token is not None:
            self.queue_token = None
            self.queue_paths.clear()
            self.set_loop()

    def adjacent_song(self, step):
        keys = list(self.library_panel.table.get_children())
        if self.song_key in keys and (index := keys.index(self.song_key) + step) in range(len(keys)):
            self.load(self.library.path_for(keys[index]))

    def stop(self):
        self.hdd.silence()
        self.studio_panel.cancel()
        if self.audio_panel.busy:
            self.audio_panel.stop()
        if self.ai_panel.busy:
            self.ai_panel.stop()
        self.cancel_playlist()
        self.recency_key = None
        self.worker.submit("stop")
        self.finish_sweep("ユーザーによる停止")
        self.refresh_controls()

    def disconnect(self):
        if self.audio_panel.busy:
            self.audio_panel.stop("USB 切断により停止")
        if self.ai_panel.busy:
            self.ai_panel.stop("USB 切断により停止")
        self.cancel_playlist()
        self.worker.submit("disconnect")
        self.finish_sweep("切断により停止")

    def change_seek(self, event):
        if event and event.type == tk.EventType.KeyRelease and event.keysym not in ("Left", "Right", "Home", "End"):
            return
        self.seek_drag = False
        self.worker.submit("seek", round(self.seek.get() * 1_000_000))

    def change_speed(self, event):
        if event and event.type == tk.EventType.KeyRelease and event.keysym not in ("Left", "Right", "Home", "End"):
            return
        self.worker.submit("speed", round(self.speed.get()))

    def refresh_controls(self):
        audio_busy = self.audio_busy
        playable = (self.ready and not self.pending_analysis and not self.diagnostic_running
                    and not audio_busy and (self.preview.get() or self.connected))
        self.play_button.configure(state="normal" if playable else "disabled")
        live = self.connected and not self.preview.get() and not self.diagnostic_running and not audio_busy
        self.test_button.configure(state="normal" if live else "disabled")
        for button in self.scan_buttons:
            button.configure(state="normal" if live else "disabled")
        self.test.configure(state="disabled" if self.diagnostic_running else "readonly")

    @property
    def audio_busy(self):
        return self.audio_panel.busy or self.ai_panel.busy or self.studio_panel.audio_busy or self.hdd.busy

    def change_audio_tab(self, _):
        tab = self.audio_tabs.index(self.audio_tabs.select())
        if (tab == 0 and self.ai_panel.busy) or (tab == 1 and self.audio_panel.busy):
            self.stop()

    def profile(self):
        return next(profile for profile in self.profiles if profile.id == int(self.profile_id.get()))

    @staticmethod
    def profile_text(value):
        return f"{value:.6f}".rstrip("0").rstrip(".") if isinstance(value, float) else str(value)

    def load_profile_editor(self):
        profile = self.profile()
        for key, var in self.profile_vars.items():
            var.set(self.profile_text(getattr(profile, key)))
        self.enabled.set(profile.enabled)
        self.role.set(profile.role)
        self.avoid.set(", ".join(f"{low:g}-{high:g}" for low, high in profile.avoid_hz))
        measured = sum(rating != RATINGS[-1] for _, rating in profile.observations)
        self.measured.set(f"観察済み {measured} 点" if profile.evaluated else "未評価のプロファイル")

    def save_settings(self, profiles):
        if self.audio_busy:
            self.stop()
        options = self.options()
        routes = []
        for motor, (track, channel) in self.route_fields.items():
            try:
                routes.append(asdict(Route(motor, int(track.get()) if track.get() else None,
                                           int(channel.get()) if channel.get() else None)))
            except ValueError:
                raise ValueError("トラックと MIDI チャンネルは整数または空欄です。") from None
        save_profiles(tuple(replace(p, enabled=p.id in self.live_enabled) for p in profiles)
                      if self.preview.get() else profiles, self.profile_path,
                      settings={"mode": options.mode, "solo": options.solo, "routes": routes,
                                "muted": sorted(options.muted), "high_order": list(options.high_order)})
        self.profiles = profiles
        self.persist_enabled()
        self.load_profile_editor()
        self.rebuild_motor_cards()
        self.rebuild_arrangement()
        self.append_log("モータープロファイルと割り当てを保存")

    def persist_enabled(self):
        enabled = {p.id for p in self.profiles if p.enabled}
        if self.preview.get():
            self.preview_enabled = enabled
        else:
            self.live_enabled = enabled
            self.library.data["enabled"] = sorted(enabled)
            try:
                self.library.save()
            except OSError as exc:
                self.show_error(str(exc))

    def replace_profile(self, profile):
        self.save_settings(tuple(profile if item.id == profile.id else item for item in self.profiles))

    def import_profiles(self):
        source = filedialog.askopenfilename(filetypes=[("Motor_Sound JSON", "*.json")])
        if source:
            try:
                source = Path(source)
                if not source.is_file():
                    raise ValueError("設定ファイルが見つかりません。")
                imported = load_profiles(source)
                legacy = load_player_settings(source)
                defaults = None
                if legacy:
                    # Old player settings stored TRACK routes as named fields.
                    defaults = SongSettings.from_json({**legacy, "routes": [
                        (entry["motor"], entry.get("track"), entry.get("channel"))
                        for entry in legacy.get("routes", [])
                    ]})
                if self.profile_path.is_file():
                    backup = self.profile_path.with_name(self.profile_path.name + f".before-import-{stamp()}")
                    atomic_write(backup, self.profile_path.read_bytes())
                enabled = {p.id for p in self.profiles if p.enabled}
                if defaults:
                    self.restore_song_settings(defaults)
                    self.new_song_defaults = defaults
                self.save_settings(tuple(replace(p, enabled=p.id in enabled) for p in imported if p.id <= 4))
            except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
                self.show_error(str(exc))

    def apply_settings(self):
        try:
            profile = self.profile()
            fields = {}
            for key, _, cast in PROFILE_FIELDS:
                value, original = self.profile_vars[key].get().strip(), getattr(profile, key)
                fields[key] = original if value == self.profile_text(original) else cast(value)
            avoid = tuple(tuple(map(float, part.strip().split("-"))) for part in self.avoid.get().split(",")
                          if part.strip())
            self.replace_profile(replace(profile, **fields, avoid_hz=avoid,
                                         enabled=self.enabled.get(), role=self.role.get()))
        except (OSError, TypeError, ValueError) as exc:
            self.show_error(str(exc))

    def run_sweep(self, single=False):
        if self.audio_busy or not self.connected or self.preview.get() or self.diagnostic_running:
            self.show_error("実機モードで Pico に接続し、実行中の試験を停止してください。")
            return
        try:
            p = self.profile()
            val = {key: var.get() for key, var in self.scan_vars.items()}
            ms, rest = int(val["ms"]), int(val["rest"])
            if p.id > self.channel_count or not p.min_ms <= ms <= p.max_ms or rest < 0:
                raise ValueError("接続機器のモーターと、プロファイル内の発音時間を指定してください。")
            self.error.set("")
            self.cancel_playlist()
            self.append_log(f"M{p.id} · {p.name} · {'単音試聴' if single else 'スイープ'} · {ms} ms")
            if single:
                self.worker.submit("audition", p, p.preview_hz(float(val["single"])), ms)
            else:
                step = None if self.half_steps.get() else float(val["step"])
                points = sweep_points(float(val["start"]), float(val["end"]), step)
                for point in points:
                    p.preview_hz(point)
                output = (DATA / "exports" if PORTABLE else Path("artifacts")) / f"sweep_m{p.id}_{stamp()}.csv"
                if not self.worker.submit("sweep", output, p, points, ms, rest, self.rated.get()):
                    return
                self.sweep_output = output
                self.clear_rating()
                self.sweep_feedback.set(f"保存先 {output}")
            self.diagnostic_running = True
            self.refresh_controls()
        except ValueError as exc:
            self.show_error(str(exc))

    def audition_scale(self):
        profile = self.profile()
        if profile.id > self.channel_count:
            self.show_error("このモーターには4ch 対応機器が必要です。")
            return
        if self.connected and not self.preview.get() and not self.diagnostic_running and not self.audio_busy:
            self.cancel_playlist()
            self.append_log(f"M{profile.id} · {profile.name} · 音階試聴")
            if self.worker.submit("scale", profile):
                self.diagnostic_running = True
                self.refresh_controls()

    def record_rating(self):
        if self.worker.rating(self.rating_token, self.sweep_rating.get(), self.sweep_notes.get()):
            self.clear_rating()
            self.sweep_feedback.set("評価を保存中…")

    def clear_rating(self):
        self.rating_token = None
        self.rate_button.configure(state="disabled")
        self.sweep_notes.set("")
        self.sweep_rating.set(RATINGS[-1])

    def finish_sweep(self, message):
        if self.sweep_output is not None:
            self.sweep_output = None
            self.clear_rating()
            self.sweep_feedback.set(message)

    def import_sweep(self):
        path = filedialog.askopenfilename(filetypes=[("CSV", "*.csv")])
        if path:
            try:
                profile = self.profile()
                observations = read_observations(Path(path), profile)
                self.sweep_observations = profile.id, observations
                self.sweep_feedback.set(f"{len(observations)} 点を読み込みました · {Path(path).name}")
            except (OSError, ValueError, TypeError) as exc:
                self.show_error(str(exc))

    def apply_sweep(self):
        profile = self.profile()
        if not self.sweep_observations or self.sweep_observations[0] != profile.id:
            self.show_error("選択中のモーターの評価 CSV を先に開いてください。")
            return
        try:
            self.replace_profile(apply_observations(profile, self.sweep_observations[1]))
            self.sweep_feedback.set("観察結果と推奨音域を保存しました。")
        except (OSError, ValueError) as exc:
            self.show_error(str(exc))

    def describe_test(self):
        title, behavior = TESTS[ALL_TEST_IDS.index(self.test.get())]
        self.test_description.set(f"{title}\n{behavior}")

    def start_diagnostic(self):
        if self.connected and not self.preview.get() and not self.diagnostic_running and not self.audio_busy:
            if self.test.get() in EXPANSION_TEST_IDS and self.channel_count < 4:
                self.show_error("T13〜T16 には4ch 対応機器が必要です。")
                return
            self.error.set("")
            self.cancel_playlist()
            self.test_active = self.test.get()
            self.diagnostic_running = True
            self.refresh_controls()
            append_text(self.diagnostic_box, f"{self.test_active} を開始 · {self.test_description.get()}")
            profile = None if self.test_active in TEST_IDS else next(
                p for p in self.profiles if p.id == (3 if self.test_active in ("T13", "T15") else 4))
            self.worker.submit("diagnostic", self.test_active, profile)

    def persist_diagnostic(self):
        if not self.test_active:
            self.show_error("観察結果を記録する試験を先に実行してください。")
            return
        message = f"{self.test_active} 観察結果 {self.test_rating.get()} · {self.test_notes.get()}"
        append_text(self.diagnostic_box, message)
        self.append_log(message)

    def display_frame(self, frame):
        self.frame = frame
        if frame.state == "playing" and self.recency_key is not None:
            key, self.recency_key = self.recency_key, None
            if key in self.library.songs:
                self.library.mark_played(key)
                self.library_panel.save()
        duration = self.song.duration_us if self.song else 0
        label = {"playing": "一時停止", "buffering": "一時停止", "paused": "再開"}.get(frame.state, "再生")
        self.play_label.set(label)
        if not self.seek_drag:
            self.seek.set(frame.position_us / 1e6)
        self.now_text.set(f"{timecode(frame.position_us)} / {timecode(duration)}")
        if frame.truncated or frame.too_short:
            self.pulse_limits.set(f"発音上限で短縮 {frame.truncated} 件  ·  最短時間未満 {frame.too_short} 件")
            if not self.pulse_label.winfo_manager():
                self.pulse_label.pack(anchor="w", pady=(2, 0))
        elif self.pulse_label.winfo_manager():
            self.pulse_label.pack_forget()
        if self.song:
            tempo = self.song.tempos[max(0, bisect_right(self.tempo_positions, frame.position_us) - 1)]
            bpm = 60_000_000 / tempo.us_per_beat * self.speed.get() / 100
            self.tempo_text.set(f"{self.speed.get():.0f}% · {bpm:.0f} BPM")
        active = {event.tone.motor: event for event in frame.events}
        usable = sum(p.enabled and self.song_use[p.id].get() and not self.mutes[p.id].get()
                     and (self.mode.get() != "SOLO" or str(p.id) == self.solo.get())
                     for p in self.active_profiles())
        self.motor_count_text.set(f"楽曲に使用可能 {usable}/{self.channel_count} ch")
        for profile in self.active_profiles():
            if profile.id not in self.motor_cards:
                continue
            event = active.get(profile.id)
            measured = (frame.channels.channel(profile.id) if frame.channels is not None
                        and len(frame.channels.channels) >= profile.id else None)
            status = "無効" if not profile.enabled else "ミュート" if self.mutes[profile.id].get() else "停止中"
            route = self.route_fields.get(profile.id)
            track = f"Track {route[0].get() or '全'} / ch {route[1].get() or '全'}" if route and self.mode.get() == "TRACK" else "自動選択"
            details = "STEP —  ·  PWM 設定 —"
            if event:
                tone = event.tone
                status = f"{'仮想発音' if self.preview.get() else '発音中'}  {note_name(tone.note)} · MIDI {tone.note}"
                if tone.note != tone.source.number:
                    status += f"（{note_name(tone.source.number)} から補正）"
                title = self.song.tracks[tone.source.track - 1] if self.song else ""
                track = f"T{tone.source.track} {title[:15]} · ch{tone.source.channel}"
                actual = (f"{measured.actual_hz:.3f} Hz" if measured and measured.state == "playing"
                          and abs(measured.requested_hz - event.millihz / 1000) < 0.001 else "—")
                details = f"STEP {event.millihz / 1000:.2f} / PWM {actual}"
            self.motor_cards[profile.id].set(f"{status}\n{self.mode.get()} · {track}\n{details}")
        self.draw()

    def draw(self, force=False):
        width, height = self.roll.winfo_width(), self.roll.winfo_height()
        position = self.frame.position_us
        rate = round(self.speed.get())
        view, zoom = self.roll_view.get(), self.zoom.get()
        key = (position // 80000, width, height, rate, view, zoom)
        if not force and self.last_draw == key:
            return
        self.last_draw = key
        self.roll.delete("all")
        if width < 40 or height < 40:
            return
        if not self.timeline_lanes:
            self.roll.create_text(16, height / 2, text="MIDI を開くと演奏イベントが表示されます。",
                                  anchor="w", fill=MUTED)
            return
        left, right = 80, width - 9
        duration = self.song.duration_us if self.song else 0
        span = max(1, duration) if zoom == "全曲" else int(zoom[:-1]) * 1_000_000
        start = min(max(0, position - span // 4), max(0, duration - span))
        end = start + span
        x = lambda at: left + (at - start) / (end - start) * (right - left)
        interval = max(250_000, ((span // max(2, (right - left) // 80) + 249_999) // 250_000) * 250_000)
        for tick in range(start // interval * interval, end, interval):
            if tick < start:
                continue
            self.roll.create_line(x(tick), 15, x(tick), height, fill=EDGE)
            self.roll.create_text(x(tick) + 3, 9, anchor="w", text=timecode(tick), fill=MUTED)
        lanes = [(motor, tones) for motor, tones in self.timeline_lanes.items() if self.roll_visible[motor].get()]
        if view != "割り当て":
            lanes.insert(0, (0, self.original_roll[1 if view == "削減・スキップ" else 0]))
        if not lanes:
            return
        lane_height = (height - 17) / len(lanes)
        for i, (motor, tones) in enumerate(lanes):
            profile = next((p for p in self.profiles if p.id == motor), None)
            color = COLORS[(motor - 1) % len(COLORS)] if profile and profile.enabled else MUTED
            top = 17 + i * lane_height
            self.roll.create_line(left, top, right, top, fill=EDGE)
            self.roll.create_text(10, top + lane_height / 2, anchor="w",
                                  fill=color, text=f"M{motor}" if motor else "元 MIDI")
            for tone in tones.visible(start, end):
                stop = limited_end(tone, rate) if motor else tone.end_us
                if stop <= start or (motor and stop - tone.start_us < tone.min_ms * 10 * rate):
                    continue
                x1, x2 = x(max(start, tone.start_us)), x(min(end, stop))
                note = tone.note if motor else tone.number
                source = tone.source if motor else tone
                outcome = self.arrangement.outcomes.get(source.id, "adopted")
                folded = motor and note != source.number
                pitch = min(1, max(0, (note - 48) / 49))
                body = min(11, max(3, lane_height - 2))
                y = top + 1 + (1 - pitch) * max(0, lane_height - body - 2)
                fill = color if motor or outcome in ("adopted", "folded") else AMBER
                rect = self.roll.create_rectangle(x1, y, max(x1 + 1, x2), y + body, fill=fill,
                                                  outline=INK if folded else "")
                detail = (f"{timecode(source.start_us)} · T{source.track} / ch {source.channel} · "
                          f"{note_name(source.number)} → {note_name(note)} · "
                          + {"adopted": "採用", "folded": "オクターブ補正", "reduced": "同時発音で削減",
                             "range": "音域外", "filtered": "割り当て対象外", "percussion": "打楽器・発音対象外"}[outcome])
                self.roll.tag_bind(rect, "<Button-1>", lambda _, message=detail: self.roll_detail.set(message))
                if x2 - x1 > 30 and body >= 9:
                    self.roll.create_text(x1 + 3, y + body / 2, text=note_name(note) + (" ↑↓" if folded else ""),
                                          anchor="w", fill=BG, font=("Segoe UI", 8, "bold"))
        self.roll.create_line(x(position), 15, x(position), height, fill=INK, width=2)

    def process(self):
        if self.closing:
            if self.worker.closed.is_set() and self.studio_panel.job is None:
                self.root.destroy()
            else:
                self.root.after(25, self.process)
            return
        for _ in range(160):
            try:
                kind, data = self.worker.messages.get_nowait()
            except Empty:
                break
            if kind == "frame":
                self.display_frame(data)
            elif kind == "song_finished":
                self.advance_playlist(data)
            elif kind == "ports":
                names = [name for name, _ in data]
                self.port.configure(values=names)
                if not self.port.get() and names:
                    self.port.set(names[0])
                if not names and not self.connected:
                    self.connection.set("COM ポート未検出")
            elif kind == "h1":
                self.hdd.receive(data)
                self.refresh_controls()
            elif kind == "connection":
                self.hdd.reset()
                self.connected = bool(data)
                if data:
                    port, version, channels = data
                    self.connection.set(f"{port} · FW {version} · {channels} ch")
                    if channels != self.channel_count:
                        self.set_channel_count(channels)
                else:
                    self.connection.set("シリアル無効" if self.preview.get() else "未接続")
                    if not self.preview.get():
                        self.cancel_playlist()
                        if self.audio_panel.busy and self.audio_panel.armed:
                            self.audio_panel.stop("USB 切断により停止")
                        if self.ai_panel.busy and self.ai_panel.armed:
                            self.ai_panel.stop("USB 切断により停止")
                self.refresh_controls()
            elif kind == "log":
                self.append_log(data)
            elif kind == "error":
                if self.audio_panel.busy and self.audio_panel.armed:
                    self.audio_panel.stop(data)
                if self.ai_panel.busy and self.ai_panel.armed:
                    self.ai_panel.stop(data)
                self.cancel_playlist()
                self.recency_key = None
                self.error.set(data)
                self.finish_sweep(f"スイープ異常 · {data}")
            elif kind == "realtime":
                source, state = data
                panel = (self.audio_panel if self.audio_panel.session is source else
                         self.ai_panel if self.ai_panel.session is source else None)
                if panel:
                    if state is None:
                        panel.stop("リアルタイム演奏を停止しました。")
                    elif isinstance(state, tuple):
                        panel.stop(state[1])
                    else:
                        marker = panel.status if panel is self.audio_panel else panel.state
                        marker.set(state)
                    self.refresh_controls()
            elif kind == "diagnostic":
                append_text(self.diagnostic_box, data)
            elif kind == "operation":
                self.diagnostic_running = bool(data) or self.sweep_output is not None
                self.refresh_controls()
            elif kind == "sweep_progress":
                output, phase, index, total, hz = data
                if output == self.sweep_output:
                    label = "発音中" if phase == "playing" else "次の発音まで休止中"
                    self.sweep_feedback.set(f"{label} · {index}/{total} · {hz:g} Hz")
            elif kind == "sweep_end":
                output, outcome = data
                if output == self.sweep_output:
                    label = {"complete": f"スイープ完了 · {output}", "cancelled": "スイープ停止"}
                    self.finish_sweep(label.get(outcome, f"スイープ異常 · {outcome}"))
            elif kind == "sweep_sample":
                output, token, reading = data
                if output == self.sweep_output:
                    self.rating_token = token
                    self.sweep_feedback.set(f"評価入力待ち · CH {reading.channel} · {reading.requested_hz:g} Hz\n"
                                            f"PWM 設定 {reading.actual_hz:.3f} Hz")
                    self.rate_button.configure(state="normal")
        self.library_panel.poll()
        self.hdd.poll()
        self.audio_panel.poll()
        self.ai_panel.poll()
        try:
            token, comparison, error = self.compare_results.get_nowait()
        except Empty:
            pass
        else:
            if token == self.analysis_id and self.comparison:
                if error:
                    self.show_error(error)
                else:
                    self.comparison = (*self.comparison[:4], comparison)
                    self.analysis_summary.set(self.analysis_base + "\n仮想比較（M4を含む）  " + " · ".join(
                        f"{n}台 {adopted}音採用 / 最大{voices}声" for n, adopted, voices in comparison))
        while True:
            try:
                token, result, error = self.results.get_nowait()
            except Empty:
                break
            if token != self.analysis_id:
                continue
            self.pending_analysis = False
            self.pending_path = None
            if error:
                self.ready = False
                self.cancel_playlist()
                self.song_stats.set("MIDI を読み込めませんでした。")
                self.show_error(error)
            else:
                self.ready_song(*result)
            self.refresh_controls()
        self.root.after(25, self.process)

    def close(self):
        if not self.closing:
            self.closing = True
            self.hdd.silence()
            self.studio_panel.cancel()
            self.audio_panel.stop()
            self.ai_panel.stop()
            self.worker.submit("close")
            self.analysis.shutdown(wait=False, cancel_futures=True)
            self.library_scan.shutdown(wait=False, cancel_futures=True)
            self.root.withdraw()


def main(argv=None):
    parser = argparse.ArgumentParser(prog="motor_sound.gui")
    parser.add_argument("--preview", action="store_true")
    parser.add_argument("--midi", type=Path, help="起動時に MIDI を開く")
    parser.add_argument("--smoke-report", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--smoke-audio", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if sys.platform == "win32":
        import ctypes
        try:
            ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except AttributeError:
            pass
    root = tk.Tk()
    if args.smoke_report:
        return portable_smoke(root, args.smoke_report, args.smoke_audio)
    app = App(root, preview=args.preview, profile_path=DATA / "motor_profiles.local.json")
    if args.midi:
        app.load(args.midi)
    root.mainloop()
    return 0


def portable_smoke(root, report, audio_path=None):
    from traceback import format_exception
    from .device import DeviceError

    # Exercise an injected connection failure without enumerating or opening physical ports.
    def missing_port(*_):
        raise DeviceError("模擬接続エラー")

    worker = Worker(connector=missing_port, ports=lambda: ())
    app = App(root, preview=True, profile_path=DATA / "motor_profiles.local.json", worker=worker)
    ports = 0
    sample = SAMPLE_DIR / "09_quartet.mid"
    app.load(sample)
    stage = 0
    result = {}
    completed = False

    def finish(error=None):
        nonlocal completed
        if completed:
            return
        completed = True
        if error:
            result["error"] = error
        log_file = report.with_suffix(".log")
        app.export_logs(log_file)
        result["log_exported"] = log_file.is_file() and "模擬接続エラー" in log_file.read_text(encoding="utf-8")
        atomic_write(report, json.dumps(result, ensure_ascii=False).encode())
        app.close()

    def callback_failed(error_type, error, traceback):
        finish("".join(format_exception(error_type, error, traceback)))

    def check():
        nonlocal stage
        if stage == 0 and app.ready and app.song_key:
            result["restored_memo"] = app.song_memo.get()
            app.song_memo.set("日本語の保存確認")
            app.save_song_settings()
            stage = 1
        elif stage == 1 and not app.pending_analysis and app.ready:
            app.play_or_pause()
            stage = 2
        elif stage == 2 and app.frame.state == "playing" and app.frame.events:
            result.update(version=APP_VERSION, preview=True, voices=len(app.frame.events), samples=len(list(SAMPLE_DIR.glob("*.mid"))),
                          ports=ports, frozen=PORTABLE, python_dll=PORTABLE and (Path(sys._MEIPASS) / "python310.dll").is_file())
            app.preview.set(False)
            app.change_mode()
            app.connect("MOCK")
            stage = 3
        elif stage == 3 and "模擬接続エラー" in app.error.get():
            result["connection_error_shown"] = True
            result.update(portable_audio_smoke(app))
            if audio_path is not None:
                app.audio_tabs.select(1)
                root.update_idletasks()
                app.ai_panel.transcribe_file(audio_path)
                stage = 4
            else:
                finish()
                return
        elif stage == 4 and not app.ai_panel.busy:
            if app.ai_panel.result is None:
                finish(app.ai_panel.state.get())
                return
            notes, events, _, runtime = app.ai_panel.result
            result.update(ai_notes=sorted({note.note for note in notes}), ai_events=len(events), ai_ms=runtime)
            app.tabs.select(6)
            app.studio_panel.set_source(audio_path)
            app.studio_panel.start_analysis()
            stage = 5
        elif stage == 5 and app.studio_panel.job is None:
            from .studio_preview import render

            panel = app.studio_panel
            if panel.analysis is None or panel.arrangement is None:
                finish(panel.status.get())
                return
            preview = report.with_name(report.stem + "-studio.wav")
            render(preview, 0, panel.analysis.duration, "サイン波", tones=panel.arrangement.tones)
            result.update(studio_notes=sorted({n.note for n in panel.analysis.corrected}),
                          studio_events=len(panel.arrangement.tones), studio_provider=panel.analysis.provider,
                          studio_preview_rendered=preview.stat().st_size > 44,
                          studio_tab=app.tabs.tab(6, "text"))
            preview.unlink()
            app.tabs.select(7)
            app.hdd.update()
            result.update(burst_us=app.hdd.plan.duration_us, on_us=app.hdd.plan.on_us,
                          tone_locked=bool(app.hdd.buttons["h1_tone"].instate(["disabled"])))
            app.hdd.mode.set("スイープ")
            app.hdd.update()
            result.update(h1_preview=app.tabs.tab(7, "text"), h1_steps=len(app.hdd.segments))
            finish()
            return
        root.after(45, check)

    root.report_callback_exception = callback_failed
    root.after(25000, lambda: finish(f"smoke timed out at stage {stage}: {app.error.get()}"))
    root.after(50, check)
    root.mainloop()
    return int("error" in result)


def portable_audio_smoke(app):
    import numpy as np
    from .audio_capture import AudioError, Endpoint, endpoints
    from .audio_live import Snapshot
    from .audio_pitch import Analyzer, PitchSettings
    from types import SimpleNamespace
    from time import monotonic

    app.preview.set(True)
    app.change_mode()
    app.tabs.select(5)
    rate = 48000
    settings = PitchSettings(mode="POLY", settle_ms=0)
    t = np.arange(settings.window) / rate
    audio = sum(.18 * np.sin(2 * np.pi * f * t) for f in (262, 440, 660)).astype(np.float32)
    now = monotonic()
    result = Analyzer(rate, 1, settings).feed(audio.tobytes(), now)
    source = SimpleNamespace(endpoint=Endpoint(0, "Synthetic", rate, 1), dropped=0, settings=settings, output=None)
    app.audio_panel.draw(source, Snapshot(result, now, now, now))
    try:
        devices, _ = endpoints()
        device_count = len(devices)
    except AudioError:
        device_count = None
    return dict(audio_tab=app.tabs.tab(5, "text"), audio_preview_notes=[p.note for p in result.stable],
                wasapi_devices=device_count, audio_preview_label=app.audio_panel.pitch.get())


if __name__ == "__main__":
    raise SystemExit(main())

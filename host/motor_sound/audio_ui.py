"""Tk view for the desktop-audio capture and analysis session."""

import threading
import tkinter as tk
from dataclasses import replace
from time import monotonic
from tkinter import ttk

from .audio_capture import AudioError, endpoints
from .audio_live import AudioSession, FRESH_SECONDS, assign
from .audio_pitch import MODES, PitchSettings
from .profiles import note_name


class AudioPanel:
    def __init__(self, app, page, colors):
        self.app, self.colors = app, colors
        self.session = None
        self.closing_session = None
        self.capture = AudioSession
        self.selection = [None]
        self.devices = None
        self.scan = None
        self.armed = False
        self.rendered = None
        self.next_draw = 0.0
        root = app.root
        self.status = tk.StringVar(root, "停止中")
        self.metrics = tk.StringVar(root)
        self.pitch = tk.StringVar(root)
        self.level = tk.DoubleVar(root)
        self.motor_labels = [tk.StringVar(root, f"M{i}  —") for i in range(1, 5)]
        self.mode = tk.StringVar(root, "MELODY")
        self.quantize = tk.BooleanVar(root, True)
        self.octave = tk.BooleanVar(root, True)
        self.motors = {i: tk.BooleanVar(root, True) for i in range(1, 5)}
        top = ttk.Frame(page)
        top.pack(fill="x", pady=(0, 6))
        ttk.Label(top, text="再生デバイス").pack(side="left")
        self.device = ttk.Combobox(top, width=39, state="readonly", values=("Windows の既定",))
        self.device.current(0)
        self.device.pack(side="left", padx=6)
        self.rescan = ttk.Button(top, text="再検索", command=self.scan_devices)
        self.rescan.pack(side="left")
        self.acquire = ttk.Button(top, text="音声取得開始", command=self.start, style="Primary.TButton")
        self.acquire.pack(side="left", padx=(8, 4))
        self.play = ttk.Button(top, text="演奏開始", command=self.play_live, state="disabled")
        self.play.pack(side="left")
        ttk.Button(top, text="STOP", command=app.stop, style="Stop.TButton").pack(side="left", padx=6)

        settings = app.card(page, "解析・割り当て")
        settings.pack(fill="x", pady=(0, 6))
        mode_row = ttk.Frame(settings)
        mode_row.pack(fill="x", pady=(0, 4))
        self.mode_choice = ttk.Combobox(mode_row, state="readonly", width=13, values=MODES, textvariable=self.mode)
        self.mode_choice.pack(side="left", padx=(0, 7))
        ttk.Label(mode_row, text="POLY は実験的").pack(side="left", padx=(0, 12))
        self.toggles = []
        for label, var in (("半音に量子化", self.quantize), ("オクターブ補正", self.octave),
                           *((f"M{i}", var) for i, var in self.motors.items())):
            toggle = ttk.Checkbutton(mode_row, text=label, variable=var)
            toggle.pack(side="left", padx=(0, 4))
            self.toggles.append(toggle)
        fields = ttk.Frame(settings)
        fields.pack(fill="x")
        self.entries = {}
        for i, (key, label, default) in enumerate((
            ("window", "FFT 窓", "4096"), ("hop_ms", "更新 ms", "20"), ("settle_ms", "安定化 ms", "40"),
            ("sensitivity", "感度", "1.0"), ("gate_db", "ゲート dBFS", "-48"),
            ("confidence", "最低信頼度", "0.45"), ("voices", "最大声数", "3"),
            ("bands", "帯域境界 Hz", "220,650"),
        )):
            row, col = divmod(i, 4)
            ttk.Label(fields, text=label).grid(row=row, column=2 * col, sticky="w", padx=(0, 5), pady=3)
            value = ttk.Entry(fields, width=11 if key == "bands" else 7)
            value.insert(0, default)
            value.grid(row=row, column=2 * col + 1, sticky="w", padx=(0, 14), pady=3)
            self.entries[key] = value

        meter = ttk.Frame(page)
        meter.pack(fill="x")
        ttk.Label(meter, text="入力レベル").pack(side="left", padx=(0, 5))
        ttk.Progressbar(meter, variable=self.level, maximum=70, length=160).pack(side="left")
        ttk.Label(meter, textvariable=self.status, style="Mode.TLabel").pack(side="left", padx=9)
        ttk.Label(page, textvariable=self.metrics, style="Muted.TLabel").pack(anchor="w")
        ttk.Label(page, textvariable=self.pitch).pack(anchor="w")
        cards = ttk.Frame(page)
        cards.pack(fill="x", pady=(2, 5))
        self.motor_values = []
        for i, label in enumerate(self.motor_labels):
            card = ttk.Label(cards, textvariable=label, width=22, foreground=colors[i])
            card.pack(side="left", padx=(0, 4))
            self.motor_values.append(card)
        scope = ttk.Frame(page)
        scope.pack(fill="both", expand=True)
        spectrum = app.card(scope, "FFT スペクトル")
        wave = app.card(scope, "入力波形 · 第1チャンネル")
        spectrum.pack(side="left", fill="both", expand=True, padx=(0, 5))
        wave.pack(side="left", fill="both", expand=True)
        self.spectrum = tk.Canvas(spectrum, height=130, width=325, bg="#111822", highlightthickness=0)
        self.waveform = tk.Canvas(wave, height=130, width=325, bg="#111822", highlightthickness=0)
        for canvas in (self.spectrum, self.waveform):
            canvas.pack(fill="both", expand=True)

    @property
    def busy(self):
        return self.session is not None

    def scan_devices(self):
        if self.busy or self.scan:
            return
        def scan():
            try:
                self.devices = endpoints()
            except AudioError as exc:
                self.devices = str(exc)
        self.scan = threading.Thread(target=scan, name="wasapi-endpoints", daemon=True)
        self.scan.start()

    def _settings(self):
        get = lambda key: self.entries[key].get()
        low, high = map(float, get("bands").split(","))
        return PitchSettings(self.mode.get(), int(get("window")), int(get("hop_ms")), int(get("settle_ms")),
                             float(get("sensitivity")), float(get("gate_db")), float(get("confidence")),
                             int(get("voices")), (low, high), self.quantize.get(), self.octave.get())

    def profiles(self):
        enabled = self.app.preview_enabled if self.app.preview.get() else self.app.live_enabled
        return tuple(replace(p, enabled=p.id in enabled and self.motors[p.id].get() and not self.app.mutes[p.id].get())
                     for p in self.app.active_profiles())

    def start(self):
        if self.app.studio_panel.audio_busy or self.app.hdd.busy:
            self.status.set("録音・試聴・HDD 診断を停止してください")
            return
        if self.busy or self.closing_session is not None or self.app.diagnostic_running or self.app.pending_analysis:
            return
        try:
            settings = self._settings()
        except (ValueError, tk.TclError):
            self.status.set("音声解析の設定値を確認してください。")
            return
        self.app.stop()
        self.session = self.capture(self.selection[max(0, self.device.current())], settings)
        self.session.start()
        self.status.set("WASAPI を開いています…")
        self.app.refresh_controls()

    def play_live(self):
        if not self.busy or self.armed or self.session.latest is None:
            return
        profiles = self.profiles()
        if not any(p.enabled for p in profiles):
            self.status.set("使用できるモーターを選んでください。")
            return
        if self.app.preview.get():
            self.status.set("プレビュー演奏中 · 実機出力なし")
        elif self.app.connected:
            self.app.worker.submit("realtime_start", self.session, profiles)
            self.status.set("発音待機中…")
        else:
            self.status.set("FW 0.3.0、0.3.1、0.4.0、0.5.0 の Pico に接続してください。")
            return
        self.armed = True

    def stop(self, message="停止中"):
        if self.session is not None:
            self.session.stop()
            self.closing_session, self.session = self.session, None
            self.armed = False
            self.level.set(0)
            self.pitch.set("")
            self.metrics.set("")
            self.spectrum.delete("all")
            self.waveform.delete("all")
            for i, label in enumerate(self.motor_labels, 1):
                label.set(f"M{i}  —")
        self.status.set(message)

    def poll(self):
        if self.devices is not None:
            if isinstance(self.devices, str):
                self.status.set(self.devices)
            else:
                devices, default = self.devices
                self.selection = [None, *devices]
                self.device.configure(values=["Windows の既定", *(
                    f"{d.name} · {d.rate / 1000:g} kHz{' · 既定' if d.index == default else ''}" for d in devices)])
                self.device.current(0)
                if not devices:
                    self.status.set("WASAPI 再生デバイスが見つかりません。")
            self.devices, self.scan = None, None
        if self.closing_session is not None and self.closing_session.closed.is_set():
            self.closing_session = None
        source = self.session
        if source is not None and source.error and (not self.armed or self.app.preview.get()):
            self.app.stop()
            self.app.append_log(f"WASAPI · {source.error}")
            self.status.set(source.error)
            source = None
        busy = source is not None
        self.acquire.configure(state="disabled" if busy or self.closing_session or self.scan else "normal")
        self.rescan.configure(state="disabled" if busy or self.scan else "normal")
        self.device.configure(state="disabled" if busy else "readonly")
        self.mode_choice.configure(state="disabled" if busy else "readonly")
        for widget in (*self.entries.values(), *self.toggles):
            widget.configure(state="disabled" if busy else "normal")
        snapshot = source.latest if busy else None
        now = monotonic()
        fresh = snapshot is not None and now - snapshot.captured <= FRESH_SECONDS
        self.play.configure(state="normal" if fresh and not self.armed else "disabled")
        if busy and source.endpoint is not None and not self.armed:
            mode = "プレビュー · 実機出力なし" if self.app.preview.get() else "演奏開始待ち"
            self.status.set(f"取得中 · {mode}")
        if busy and not fresh:
            self.level.set(0)
            self.pitch.set("音声データ待ち")
            if self.rendered is not None:
                self.rendered = None
                self.spectrum.delete("all")
                self.waveform.delete("all")
                for i, label in enumerate(self.motor_labels, 1):
                    label.set(f"M{i}  —")
        if fresh and now >= self.next_draw and snapshot is not self.rendered:
            self.next_draw, self.rendered = now + 0.06, snapshot
            self.draw(source, snapshot)

    def draw(self, source, snapshot):
        result = snapshot.analysis
        self.level.set(max(0, min(70, result.level_db + 70)))
        self.pitch.set("無音" if result.silent else "  ·  ".join(
            f"{p.hz:.1f} Hz {note_name(p.note)} ({p.confidence:.0%})" for p in result.stable) or "音程を推定中…")
        device = source.endpoint
        timing = max(0, (snapshot.analyzed - snapshot.captured) * 1000)
        output, step = source.output or ((), None)
        step_text = f"  ·  取得末尾→STEP予定 {(step[3] - step[0].captured) * 1000:.1f} ms" if step else ""
        self.metrics.set(f"{device.rate / 1000:g} kHz / {device.channels} ch  ·  {result.level_db:.1f} dBFS  ·  "
                         f"解析 {result.elapsed_ms:.1f} ms  ·  取得末尾→解析 {timing:.1f} ms  ·  "
                         f"欠落 {source.dropped}  ·  即時指令（先行バッファなし）{step_text}")
        profiles = self.profiles()
        enabled = {profile.id for profile in profiles if profile.enabled}
        voices = {voice.channel: voice for voice in assign(result.stable, profiles, source.settings)}
        sent = dict(output)
        for i, label in enumerate(self.motor_labels, 1):
            voice = voices.get(i)
            hz = sent.get(i) if source.output is not None else voice.frequency if voice else None
            label.set(f"M{i}  {hz:.1f} Hz" if hz else f"M{i}  {'—' if i in enabled else '無効'}")
            self.motor_values[i - 1].configure(foreground=self.colors[i - 1] if i in enabled else "#a6b8c9")
        self._plot(self.spectrum, result.spectrum, -85, 0, f"0 — {len(result.spectrum) * device.rate / source.settings.window / 1000:.1f} kHz")
        self._plot(self.waveform, result.waveform, -1, 1, f"{source.settings.window / device.rate * 1000:.0f} ms")

    def _plot(self, canvas, values, low, high, axis):
        canvas.delete("all")
        width, height = canvas.winfo_width() - 12, canvas.winfo_height() - 19
        if width < 8 or height < 8 or len(values) < 2:
            return
        canvas.create_line(5, height // 2, width, height // 2, fill="#344357")
        points = []
        for i, value in enumerate(values):
            points.extend((5 + i * (width - 5) / (len(values) - 1),
                           height * (1 - (min(high, max(low, value)) - low) / (high - low))))
        canvas.create_line(*points, fill=self.colors[0])
        canvas.create_text(5, height + 10, anchor="w", fill="#a6b8c9", text=axis)

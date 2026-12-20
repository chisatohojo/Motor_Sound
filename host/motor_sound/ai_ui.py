"""Desktop AI and offline transcription controls."""

import csv
import io
import json
import tkinter as tk
from dataclasses import replace
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Event, Thread
from time import monotonic
from tkinter import filedialog, ttk

from .ai_live import AiSession, Scheduled
from .audio_capture import endpoints
from .library import atomic_write
from .music_voices import motor_arrangement
from .player import Capability, Window
from .transcription import BasicPitch, MODEL, PRESETS, open_audio, save_midi

VOICES = {"melody": "主旋律", "bass": "ベース", "countermelody": "対旋律", "harmony": "伴奏", "": "未分類"}


class AiPanel:
    def __init__(self, app, page, colors):
        self.app, self.colors = app, colors
        self.session = self.closing_session = None
        self.armed = False
        self.devices = (None,)
        self.tasks = SimpleQueue()
        self.offline_cancel = None
        self.offline_path = None
        self.result = None
        self.scan_pending = False
        self.last_draw = 0.
        root = app.root
        self.state = tk.StringVar(root, "停止中")
        self.metrics = tk.StringVar(root)
        self.detail = tk.StringVar(root)
        self.preset = tk.StringVar(root, "MUSIC")
        self.delay = tk.StringVar(root, "5")
        controls = ttk.Frame(page)
        controls.pack(fill="x", pady=(0, 5))
        ttk.Label(controls, text="再生デバイス").pack(side="left")
        self.endpoint = ttk.Combobox(controls, width=31, state="readonly", values=("Windows の既定",))
        self.endpoint.current(0)
        self.endpoint.pack(side="left", padx=5)
        self.scan = ttk.Button(controls, text="再検索", command=self.scan_devices)
        self.scan.pack(side="left")
        self.capture = ttk.Button(controls, text="音声取得開始", command=self.start, style="Primary.TButton")
        self.capture.pack(side="left", padx=(8, 4))
        self.play = ttk.Button(controls, text="演奏開始", command=self.arm, state="disabled")
        self.play.pack(side="left")
        ttk.Button(controls, text="STOP", command=app.stop, style="Stop.TButton").pack(side="left", padx=5)

        settings = ttk.Frame(page)
        settings.pack(fill="x", pady=(0, 6))
        self.mode = ttk.Combobox(settings, width=11, state="readonly", values=tuple(PRESETS), textvariable=self.preset)
        self.mode.pack(side="left", padx=(0, 6))
        self.mode.bind("<<ComboboxSelected>>", lambda _: self.delay.set(f"{PRESETS[self.preset.get()][0]:g}"))
        ttk.Label(settings, text="設定遅延（秒）").pack(side="left")
        self.delay_field = ttk.Entry(settings, width=5, textvariable=self.delay)
        self.delay_field.pack(side="left", padx=6)
        ttk.Label(settings, text=MODEL, style="Muted.TLabel").pack(side="left", padx=8)
        self.motors = {i: tk.BooleanVar(root, i in app.live_enabled) for i in range(1, 5)}
        self.motor_buttons = []
        for i, flag in self.motors.items():
            control = ttk.Checkbutton(settings, text=f"M{i}", variable=flag)
            control.pack(side="left")
            self.motor_buttons.append(control)

        files = ttk.Frame(page)
        files.pack(fill="x", pady=(0, 5))
        self.offline = ttk.Button(files, text="音声ファイルを採譜", command=self.open_offline)
        self.offline.pack(side="left", padx=(0, 4))
        self.exports = []
        for title, command in (("MIDI 保存", self.export_midi), ("MIDI 保存して開く", lambda: self.export_midi(True)),
                               ("音符 CSV", lambda: self.export("notes")), ("割り当て CSV", lambda: self.export("motors")),
                               ("分析・遅延 JSON", lambda: self.export("analysis"))):
            button = ttk.Button(files, text=title, command=command, state="disabled")
            button.pack(side="left", padx=(0, 4))
            self.exports.append(button)

        ttk.Label(page, textvariable=self.state, style="Mode.TLabel").pack(anchor="w")
        ttk.Label(page, textvariable=self.metrics, style="Muted.TLabel").pack(anchor="w", pady=2)
        ttk.Label(page, textvariable=self.detail).pack(anchor="w", pady=(0, 4))
        card = app.card(page, "ピアノロール　未確定 · 確定 · 採用 · 削減 · 現在位置")
        card.pack(fill="both", expand=True)
        self.roll = tk.Canvas(card, background="#111822", highlightthickness=0, height=165)
        self.roll.pack(fill="both", expand=True)
        self.roll.bind("<Configure>", lambda _: self.redraw())

    @property
    def busy(self):
        return self.session is not None or self.offline_cancel is not None

    def scan_devices(self):
        if self.scan_pending or self.busy:
            return
        self.scan_pending = True

        def scan():
            try:
                devices, _ = endpoints()
                self.tasks.put(("devices", devices))
            except Exception as exc:
                self.tasks.put(("devices", str(exc)))
        Thread(target=scan, daemon=True).start()

    def start(self):
        if self.app.studio_panel.audio_busy or self.app.hdd.busy:
            self.state.set("録音・試聴・HDD 診断を停止してください")
            return
        if self.busy or self.closing_session or self.app.diagnostic_running or self.app.pending_analysis:
            return
        try:
            endpoint = self.devices[max(0, self.endpoint.current())]
            session = AiSession(endpoint, self.preset.get(), float(self.delay.get()), self.profiles())
        except (ValueError, IndexError) as exc:
            self.state.set(str(exc))
            return
        self.app.stop()
        self.result = None
        self.session = session
        self.session.start()
        self.state.set("CPU モデル・WASAPI を開いています…")
        self.app.refresh_controls()

    def arm(self):
        source = self.session
        if source is None or self.armed or source.latest is None:
            return
        preview = self.app.preview.get()
        if not preview and not self.app.connected:
            self.state.set("FW 0.3.0、0.3.1、0.4.0、0.5.0 の Pico に接続してください。")
            return
        if not any(p.enabled for p in source.profiles):
            self.state.set("使用できるモーターがありません。")
            return
        try:
            source.arm(preview=preview)
        except ValueError as exc:
            self.state.set(str(exc))
            return
        self.armed = True
        self.state.set("演奏バッファ充填中")
        if not preview:
            self.app.worker.submit("ai_start", source, source.profiles)

    def stop(self, message="停止中"):
        if self.offline_cancel:
            self.offline_cancel.set()
            self.offline_cancel = None
        if self.session:
            if self.session.latest is not None:
                self.result = self.snapshot(self.session)
            self.session.stop()
            self.closing_session, self.session = self.session, None
        self.armed = False
        self.state.set(message)

    def open_offline(self):
        if self.busy:
            return
        path = filedialog.askopenfilename(filetypes=[("音声", "*.wav *.flac *.mp3"), ("すべて", "*.*")])
        if path:
            self.transcribe_file(Path(path))

    def transcribe_file(self, path):
        self.app.stop()
        self.result = None
        self.offline_path = path
        token = self.offline_cancel = Event()
        profiles = self.profiles()
        mode = self.preset.get()
        self.state.set(f"OFFLINE 採譜中 · {path.name}")
        self.app.refresh_controls()

        def run():
            try:
                transcription = BasicPitch().transcribe(open_audio(path), mode, token.is_set)
                notes, arrangement = motor_arrangement(transcription.notes, transcription.duration, profiles, mode)
                window = Window(arrangement, round(transcription.duration * 1e6), 0, 100, Capability(channels=4))
                events = tuple(Scheduled(e.at_ms, e.tone.motor, e.millihz, e.duration_ms, e.tone.source.number)
                               for e in window.events)
                self.tasks.put(("offline", (token, (notes, events, transcription.duration, transcription.inference_ms))))
            except InterruptedError:
                return
            except Exception as exc:
                self.tasks.put(("offline", (token, str(exc))))
        Thread(target=run, name="motor-sound-offline", daemon=True).start()

    def profiles(self):
        enabled = self.app.preview_enabled if self.app.preview.get() else self.app.live_enabled
        available = self.app.active_profiles() if self.app.connected else self.app.profiles
        return tuple(replace(profile, enabled=profile.id in enabled and self.motors[profile.id].get()
                             and not self.app.mutes[profile.id].get()) for profile in available)

    def poll(self):
        while True:
            try:
                kind, data = self.tasks.get_nowait()
            except Empty:
                break
            if kind == "devices":
                self.scan_pending = False
                if isinstance(data, str):
                    self.state.set(data)
                else:
                    self.devices = (None, *data)
                    self.endpoint.configure(values=("Windows の既定", *(d.name for d in data)))
                    self.endpoint.current(0)
            else:
                token, value = data
                if token is not self.offline_cancel:
                    continue
                self.offline_cancel = None
                if isinstance(value, str):
                    self.state.set(value)
                else:
                    self.result = value
                    self.state.set("OFFLINE 採譜完了")
                    notes, events, duration, elapsed = value
                    self.metrics.set(f"{len(notes)} 音 · {len(events)} モーターイベント · {duration:.1f} 秒 · 推論 {elapsed:.0f} ms")
                    self.redraw()
                self.app.refresh_controls()
        if self.closing_session is not None and self.closing_session.closed.is_set():
            self.closing_session = None
        if self.session is not None and self.session.error and (not self.armed or self.app.preview.get()):
            message = self.session.error
            self.app.stop()
            self.app.append_log(f"AI · {message}")
            self.state.set(message)
        busy = self.busy
        self.capture.configure(state="disabled" if busy or self.closing_session else "normal")
        self.offline.configure(state="disabled" if busy else "normal")
        self.scan.configure(state="disabled" if busy or self.scan_pending else "normal")
        self.mode.configure(state="disabled" if busy else "readonly")
        self.endpoint.configure(state="disabled" if busy else "readonly")
        self.delay_field.configure(state="disabled" if busy else "normal")
        enabled = self.app.preview_enabled if self.app.preview.get() else self.app.live_enabled
        for motor, button in enumerate(self.motor_buttons, 1):
            button.configure(state="disabled" if busy or motor not in enabled else "normal")
        self.play.configure(state="normal" if self.session and self.session.latest and not self.armed else "disabled")
        for button in self.exports:
            button.configure(state="normal" if self.result or (self.session and self.session.latest) else "disabled")
        if self.session and monotonic() >= self.last_draw + .15:
            self.last_draw = monotonic()
            self.redraw()

    @staticmethod
    def snapshot(source):
        frame = source.latest
        return frame.inferred, frame.adopted, frame.captured_ms / 1000, frame.latency_ms

    def redraw(self):
        position = None
        boundary = float("inf")
        if self.session and self.session.latest:
            frame = self.session.latest
            base = self.session.timeline.base
            boundary = frame.finalized_ms / 1000
            if self.armed:
                if self.app.preview.get():
                    delta = monotonic() - self.session.armed_at - self.session.delay
                    if delta >= 0:
                        position = base / 1000 + delta
                    self.state.set("プレビュー演奏中" if delta >= 0 else "プレビュー充填中")
                elif self.session.output:
                    status, elapsed, _ = self.session.output
                    position = (base + elapsed) / 1000
                    self.state.set({"running": "演奏中", "armed": "開始待機"}.get(status, status))
            else:
                self.state.set("音声取得中 · 演奏開始待ち")
            ahead = max(0, boundary - (position if position is not None else (base or 0) / 1000))
            buf = self.session.output[2] if self.session.output else 0
            where = f"{position:.2f} 秒" if position is not None else "待機"
            captured = self.session.ring.position_ms / 1000
            delay = f" · 推定遅延 {captured - position:.2f} 秒" if position is not None else ""
            self.metrics.set(f"取得 {captured:.2f} 秒 · 採譜 {frame.captured_ms / 1000:.2f} 秒 · "
                             f"確定 {boundary:.2f} 秒 · 演奏 {where}{delay} · 先行 {ahead:.2f} 秒 · Pico {buf} ms")
            notes, events, duration, runtime = self.snapshot(self.session)
            where_ms = position * 1000 if position is not None else frame.finalized_ms - 350
            playing = {event.channel: event.mhz / 1000 for event in events
                       if event.at <= where_ms < event.at + event.duration}
            enabled = {profile.id for profile in self.session.profiles if profile.enabled}
            motors = " / ".join(f"M{i} {playing[i]:.0f}Hz" if i in playing else f"M{i} {'—' if i in enabled else '無効'}"
                                for i in range(1, 5))
            parts = [f"{VOICES[tag]} {sum(n.voice == tag for n in notes)}" for tag in VOICES if tag]
            self.detail.set(f"{len(notes)} 音 · {runtime:.0f} ms · CPU {frame.cpu_pct:.1f}% · "
                            f"信頼度 {sum(n.confidence for n in notes) / max(1, len(notes)):.0%}"
                            f"\n{' / '.join(parts)} · {motors}")
            origin = max(0., duration - 10.)
        elif self.result:
            notes, events, duration, _ = self.result
            origin = 0.
        else:
            self.roll.delete("all")
            return
        self._roll(notes, events, origin, max(duration, origin + 1), boundary, position)

    def _roll(self, notes, events, origin, end, boundary, position):
        canvas = self.roll
        canvas.delete("all")
        width, height = canvas.winfo_width(), canvas.winfo_height() - 24
        if width < 60 or height < 55:
            return
        dx = (width - 65) / (end - origin)
        step_seconds = max(1, round((end - origin) / 8))
        for second in range(int(origin) + 1, int(end) + 1, step_seconds):
            x = 48 + (second - origin) * dx
            canvas.create_line(x, 0, x, height, fill="#344357")
            canvas.create_text(x, height + 10, fill="#a6b8c9", text=f"{second}s")
        for key in (36, 48, 60, 72, 84, 96):
            y = height - (key - 21) * height / 88
            canvas.create_text(23, y, fill="#a6b8c9", text=f"C{key // 12 - 1}")
        adopted = {(round(e.at / 1000, 1), e.pitch) for e in events}
        for n in notes[-1200:]:
            if n.end <= origin or n.start >= end:
                continue
            y = height - (n.note - 21) * height / 88
            accepted = (round(n.start, 1), n.note) in adopted
            color = "#879caf" if n.start >= boundary else "#526271" if not accepted else "#d1dcef"
            canvas.create_rectangle(48 + (max(origin, n.start) - origin) * dx, y - 2,
                                    48 + (n.end - origin) * dx, y + 2, fill=color, outline="")
        for e in events[-1600:]:
            left, right = e.at / 1000, (e.at + e.duration) / 1000
            if right <= origin or left >= end:
                continue
            y = height - (e.pitch - 21) * height / 88
            canvas.create_line(48 + (max(origin, left) - origin) * dx, y,
                               48 + (min(end, right) - origin) * dx, y,
                               width=2, fill=self.colors[e.channel - 1])
        if position is not None:
            x = 48 + (position - origin) * dx
            canvas.create_line(x, 0, x, height, fill="white")

    def _report(self):
        return self.snapshot(self.session) if self.session and self.session.latest else self.result

    def _path(self, suffix):
        filename = filedialog.asksaveasfilename(defaultextension=suffix, filetypes=[(suffix, f"*{suffix}")])
        if not filename:
            return None
        path = Path(filename)
        if self.offline_path and path.resolve() == self.offline_path.resolve():
            self.state.set("入力音声とは別のファイル名を指定してください。")
            return None
        return path

    def export_midi(self, play=False):
        snapshot = self._report()
        if snapshot and (path := self._path(".mid")):
            try:
                save_midi(path, snapshot[0])
            except OSError as exc:
                self.state.set(str(exc))
                return
            if play:
                self.app.stop()
                self.app.load(path)
                self.app.tabs.select(self.app.home)

    def export(self, kind):
        report = self._report()
        if not report or not (path := self._path(".json" if kind == "analysis" else ".csv")):
            return
        notes, events, duration, runtime = report
        if kind == "analysis":
            data = json.dumps(dict(model=MODEL, mode=self.preset.get(), duration_s=duration, notes=len(notes),
                                   motor_events=len(events), inference_ms=runtime, status=self.metrics.get()),
                              ensure_ascii=False, indent=2)
        else:
            stream = io.StringIO()
            writer = csv.writer(stream)
            if kind == "notes":
                writer.writerow(("start_s", "end_s", "note", "strength", "confidence", "voice"))
                writer.writerows((n.start, n.end, n.note, n.strength, n.confidence, VOICES[n.voice]) for n in notes)
            else:
                writer.writerow(("onset_ms", "motor", "millihz", "duration_ms", "source_note"))
                writer.writerows((e.at, e.channel, e.mhz, e.duration, e.pitch) for e in events)
            data = stream.getvalue()
        try:
            atomic_write(path, data.encode("utf-8-sig" if kind != "analysis" else "utf-8"))
        except OSError as exc:
            self.state.set(str(exc))

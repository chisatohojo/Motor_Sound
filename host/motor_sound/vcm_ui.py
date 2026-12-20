"""H1 panel. Only the worker can issue real commands."""

from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import tkinter as tk
from tkinter import filedialog, ttk
import wave

import numpy as np

from .vcm import Burst
from .vcm_preview import (MODES, GAP_US, NOTES, RATINGS, burst_levels, electrical,
                          reference_pcm, save_evaluation, sequence)

FINITE = "バースト"


class HddPanel:
    def __init__(self, app, parent, background, ink, aqua, amber):
        self.app, self.parent = app, parent
        self.ink, self.aqua, self.amber = ink, aqua, amber
        self.identity = self.status = self.pending = self.playing = None
        self.capability = tk.StringVar(parent, "未接続")
        self.output = tk.StringVar(parent, "H1 無効")
        self.detail = tk.StringVar(parent)
        self.reason = tk.StringVar(parent)
        self.lock = tk.StringVar(parent)
        self.width = tk.StringVar(parent, "1")
        self.mode = tk.StringVar(parent, FINITE)
        self.note = tk.StringVar(parent, "A4")
        self.tone_hz = tk.StringVar(parent, "440")
        self.tone_duty = tk.StringVar(parent, "20")
        self.cycles = tk.StringVar(parent, "2")
        self.timing = tk.StringVar(parent)
        self.condition = tk.StringVar(parent)
        self.circuit_inputs = [tk.StringVar(parent, s) for s in ("3.3", "300", "8.6")]
        self.plan = self.record = self.awaiting = None
        self.hz = tk.StringVar(parent, "100")
        self.end_hz = tk.StringVar(parent, "500")
        self.duty = tk.StringVar(parent, "50")
        self.rating = tk.StringVar(parent, RATINGS[0])
        self.memo = tk.StringVar(parent)
        self.caption = tk.StringVar(parent)
        self.preview_info = tk.StringVar(parent)
        self.last_signature = None
        self.segments = ()
        self.buttons = {}
        parent.columnconfigure(1, weight=1)
        parent.rowconfigure(1, weight=1)
        top = ttk.Frame(parent)
        top.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 5))
        ttk.Label(top, text="H1   Toshiba DT01ACA050  ·  DRV8833 A").pack(side="left")
        ttk.Label(top, textvariable=app.connection, style="Muted.TLabel").pack(side="right")
        live = ttk.LabelFrame(parent, text="H1 出力・単発診断", padding=7)
        live.grid(row=1, column=0, sticky="nsew", padx=(0, 8))
        for var in (self.capability, self.output, self.detail, self.reason):
            ttk.Label(live, textvariable=var).pack(anchor="w", pady=1)
        settings = ttk.Frame(live)
        settings.pack(fill="x", pady=6)
        ttk.Label(settings, text="パルス幅 (ms)").pack(side="left")
        self.selector = ttk.Combobox(settings, textvariable=self.width, width=4, values=range(1, 6), state="readonly")
        self.selector.pack(side="left", padx=7)
        ttk.Label(settings, text="Duty 100%").pack(side="left")
        keys = (("h1_arm", "H1 有効化"), ("h1_disarm", "H1 無効化"), ("forward", "正方向単発"),
                ("reverse", "逆方向単発"), ("h1_stop", "H1 停止"), ("emergency", "緊急停止"))
        actions = ttk.Frame(live)
        actions.pack(fill="x")
        for index, (key, text) in enumerate(keys):
            button = ttk.Button(actions, text=text, command=lambda k=key: self.action(k),
                                style="Stop.TButton" if key == "emergency" else "TButton", width=14)
            button.grid(row=index // 2, column=index % 2, sticky="ew", padx=2, pady=2)
            actions.columnconfigure(index % 2, weight=1)
            self.buttons[key] = button
        ttk.Label(live, textvariable=self.lock, wraplength=300, foreground=amber).pack(anchor="w", pady=5)
        circuit = ttk.Frame(live)
        circuit.pack(fill="x")
        for i, (name, var) in enumerate(zip(("VM V", "直列 Ω", "巻線 Ω"), self.circuit_inputs)):
            ttk.Label(circuit, text=name).grid(row=0, column=i, sticky="w")
            ttk.Entry(circuit, textvariable=var, width=8).grid(row=1, column=i, padx=(0, 6))
            var.trace_add("write", self.calculate)
        ttk.Label(live, textvariable=self.condition, style="Muted.TLabel").pack(anchor="w", pady=3)
        self.calculate()

        panel = ttk.LabelFrame(parent, text="有限バースト  ·  1 回ごとに有効化", padding=7)
        panel.grid(row=1, column=1, sticky="nsew")
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(4, weight=1)
        tone = ttk.Frame(panel)
        tone.grid(row=0, column=0, sticky="ew")
        for i, (name, var) in enumerate((("音名", self.note), ("周波数 Hz", self.tone_hz),
                                         ("Duty %", self.tone_duty), ("周期数", self.cycles))):
            ttk.Label(tone, text=name).grid(row=0, column=i, sticky="w")
            if i == 0:
                field = ttk.Combobox(tone, values=tuple(NOTES), textvariable=var, width=6, state="readonly")
                field.bind("<<ComboboxSelected>>", lambda _: self.tone_hz.set(str(NOTES[self.note.get()])))
                self.notes = field
            else:
                field = (ttk.Combobox(tone, textvariable=var, values=tuple(range(250, 1001, 50)), width=8)
                         if i == 1 else ttk.Entry(tone, textvariable=var, width=8))
                var.trace_add("write", self.edit_tone)
            field.grid(row=1, column=i, padx=(0, 10))
        fire = ttk.Button(tone, text="バースト発音", command=lambda: self.action("h1_tone"), state="disabled")
        fire.grid(row=0, column=4, rowspan=2, sticky="e")
        tone.columnconfigure(4, weight=1)
        self.buttons["h1_tone"] = fire
        ttk.Label(panel, textvariable=self.timing, foreground=aqua).grid(row=1, column=0, sticky="w", pady=3)
        fields = ttk.Frame(panel)
        fields.grid(row=2, column=0, sticky="w")
        self.inputs = []
        self.pc_fields = []
        for i, (label, var) in enumerate((("PC プレビュー", self.mode), ("開始 Hz", self.hz),
                                         ("終了 Hz", self.end_hz), ("Duty %", self.duty))):
            title = ttk.Label(fields, text=label)
            title.grid(row=0, column=i, padx=3, sticky="w")
            widget = (ttk.Combobox(fields, values=(FINITE, *MODES), textvariable=var, width=11, state="readonly") if not i
                      else ttk.Entry(fields, textvariable=var, width=9))
            widget.grid(row=1, column=i, padx=3, sticky="w")
            self.inputs.append(widget)
            if i:
                self.pc_fields.extend((title, widget))
        self.inputs[0].bind("<<ComboboxSelected>>", lambda _: self.update())
        ttk.Label(panel, textvariable=self.caption).grid(row=3, column=0, sticky="w", pady=2)
        self.plot = tk.Canvas(panel, height=65, width=340, bg=background, highlightthickness=0)
        self.plot.grid(row=4, column=0, sticky="nsew")
        self.plot.bind("<Configure>", lambda _: self.draw())
        ttk.Label(panel, textvariable=self.preview_info, wraplength=490, style="Muted.TLabel").grid(
            row=5, column=0, sticky="w", pady=2)
        play = ttk.Frame(panel)
        play.grid(row=6, column=0, sticky="w")
        for i, (name, callback) in enumerate((("波形更新", self.update), ("PC 参考試聴", self.listen),
                                              ("試聴停止", self.silence))):
            button = ttk.Button(play, text=name, command=callback)
            button.pack(side="left", padx=2)
            self.inputs.append(button)
        notes = ttk.Frame(panel)
        notes.grid(row=7, column=0, sticky="ew", pady=(5, 0))
        ttk.Label(notes, text="評価").pack(side="left")
        grade = ttk.Combobox(notes, textvariable=self.rating, values=RATINGS, state="readonly", width=12)
        grade.pack(side="left", padx=4)
        ttk.Label(notes, text="備考").pack(side="left")
        memo = ttk.Entry(notes, textvariable=self.memo)
        memo.pack(side="left", expand=True, fill="x", padx=3)
        self.export = ttk.Button(notes, text="CSV 保存", command=self.save)
        self.export.pack(side="right")
        self.log_box = tk.Text(parent, height=2, bg=background, fg=ink, relief="flat", state="disabled",
                               font=("Yu Gothic UI", 9), padx=6, pady=3)
        self.log_box.grid(row=3, column=0, columnspan=2, sticky="ew")
        ttk.Label(parent, text="H1 通信ログ").grid(row=2, column=0, sticky="w", pady=(4, 2))
        self.edit_tone()

    def calculate(self, *_):
        try:
            self.circuit = electrical(*(float(var.get()) for var in self.circuit_inputs))
            self.condition.set(f"定常計算  {self.circuit[3]:.2f} mA  ·  直列 {self.circuit[4]:.1f} mW\n実測・安全保証なし  ·  出力設定に影響なし")
        except ValueError:
            self.circuit = None
            self.condition.set("回路条件を確認してください")

    def edit_tone(self, *_):
        self.note.set(next((k for k, v in NOTES.items() if str(v) == self.tone_hz.get()), "任意"))
        try:
            fields = (self.tone_hz.get(), self.tone_duty.get(), self.cycles.get())
            if not all(v.isdecimal() and len(v) <= 4 for v in fields):
                raise ValueError("周波数・Duty・周期数は整数で入力してください")
            b = self.plan = Burst(*map(int, fields))
            self.timing.set(f"計算  {b.frequency:.3f} Hz   発音 {b.duration_us / 1000:.3f} ms   合計通電 {b.on_us / 1000:.3f} ms")
        except ValueError as exc:
            self.plan = None
            self.timing.set(str(exc))
        self.last_signature = None
        if hasattr(self.app, "hdd"):
            self.refresh()
        else:
            self.update()

    @property
    def busy(self):
        return bool(self.pending or self.playing or (self.status and self.status.state != "idle"))

    def reset(self):
        self.silence()
        self.record = self.awaiting = None
        self.identity = self.status = self.pending = None
        self.last_signature = None
        self.capability.set("H1 未接続")

    def receive(self, data):
        self.pending = None
        if data:
            self.identity, self.status = data
            self.capability.set("FW 対応  ·  単発＋バースト" if self.status.tone_capable else "FW 対応  ·  単発のみ")
            if self.awaiting is not None and self.status.state == "idle":
                if self.status.reason == "COMPLETE":
                    self.record = (self.status, self.awaiting)
                self.awaiting = None
        else:
            self.identity = self.status = self.record = self.awaiting = None
            self.capability.set("H1 非対応  ·  FW 0.4.0 以降が必要です")
        self.refresh()

    def blocked(self):
        app = self.app
        return (app.frame.state in ("playing", "buffering") or app.diagnostic_running or app.pending_analysis
                or app.audio_panel.busy or app.ai_panel.busy or app.studio_panel.audio_busy
                or app.audio_panel.closing_session or app.ai_panel.closing_session)

    def refresh(self):
        preview = self.app.preview.get()
        state = self.status
        blocked = bool(self.blocked())
        connected = not preview and self.app.connected and state is not None
        signature = (preview, connected, blocked, state, self.pending, bool(self.playing), self.mode.get())
        if self.last_signature == signature:
            return
        self.last_signature = signature
        armed = connected and state.state == "armed"
        ready = connected and not blocked and not self.pending
        if preview:
            self.capability.set("PC プレビュー  ·  実機出力なし")
        phase = state.state if connected else "idle"
        self.output.set({"idle": "H1 無効  ·  待機", "armed": "H1 有効  ·  1 回受付",
                         "waking": "H1 有効  ·  復帰待ち", "pulse": "H1 有効  ·  単発出力中",
                         "burst": "H1 有効  ·  バースト駆動中"}[phase])
        if connected and state.burst:
            b = state.burst
            self.detail.set(f"直近  {b.hz} Hz  ·  {b.duty}%  ·  {b.cycles} 周期")
        elif connected and (self.record or self.awaiting):
            self.detail.set(f"直近  {'逆方向' if state.reverse else '正方向'}  {state.width} ms")
        else:
            self.detail.set("直近の指令  —")
        self.reason.set(f"停止理由  {state.reason}" if connected else "停止理由  —")
        if blocked:
            reason = "演奏・音声取得・ほかの診断を停止してください"
        elif preview:
            reason = "プレビュー中は実機操作を無効にしています"
        elif not connected:
            reason = "対応する Pico 2 に接続してください"
        elif self.pending:
            reason = "指令の応答待ち"
        elif state.cooldown:
            reason = f"次の有効化まで {state.cooldown} ms"
        elif phase == "idle":
            reason = "出力ごとに H1 を有効化してください"
        elif armed:
            reason = "1 回の出力で自動解除します"
        else:
            reason = "出力中は追加指令を受け付けません"
        self.lock.set(reason)
        for key, button in self.buttons.items():
            enabled = {"h1_arm": ready and phase == "idle" and not state.cooldown,
                       "forward": ready and armed, "reverse": ready and armed,
                       "h1_tone": ready and armed and state.tone_capable and self.plan is not None,
                       "h1_disarm": connected and self.busy, "h1_stop": connected and self.busy,
                       "emergency": True}[key]
            button.configure(state="normal" if enabled else "disabled")
        self.selector.configure(state="readonly" if ready and phase in ("idle", "armed") else "disabled")
        finite = not preview or self.mode.get() == FINITE
        for field in self.pc_fields:
            if finite:
                field.grid_remove()
            else:
                field.grid()
        for i, widget in enumerate(self.inputs):
            widget.configure(state=("readonly" if isinstance(widget, ttk.Combobox) else "normal")
                             if preview and not blocked and not (finite and 1 <= i <= 3) else "disabled")
        self.export.configure(state="normal" if preview or self.record else "disabled")
        if not blocked and not self.playing:
            self.update()

    def action(self, key):
        if key == "emergency":
            self.app.stop()
            return
        self.refresh()
        if self.buttons[key].instate(["disabled"]):
            return
        args = (self.identity,)
        if key in ("forward", "reverse"):
            args += (self.status.key, int(key == "reverse"), int(self.width.get()))
            key = "h1_pulse"
        elif key == "h1_tone":
            args += (self.status.key, self.plan.hz, self.plan.duty, self.plan.cycles)
        if self.app.worker.submit(key, *args):
            if key in ("h1_pulse", "h1_tone"):
                self.record = None
                self.awaiting = self.circuit or ()
                self.rating.set(RATINGS[0])
                self.memo.set("")
            self.pending = key
            self.refresh()
            self.app.refresh_controls()
        else:
            self.lock.set("ほかの処理が完了してから操作してください")

    def update(self):
        if not self.app.preview.get() or self.mode.get() == FINITE:
            self.segments = (self.plan,) if self.plan else ()
            self.index = 0
            self.draw()
            return
        try:
            self.segments = sequence(self.mode.get(), float(self.hz.get()), float(self.end_hz.get()), int(self.duty.get()))
        except ValueError:
            self.caption.set("周波数 10～1000 Hz、Duty 1～100% を指定してください")
            self.segments = ()
            self.plot.delete("all")
            return
        self.index = 0
        self.draw()

    def draw(self):
        canvas = self.plot
        canvas.delete("all")
        if not self.segments:
            self.caption.set("設定を確認してください")
            self.preview_info.set("")
            return
        part = self.segments[self.index]
        width, height = canvas.winfo_width(), canvas.winfo_height()
        if isinstance(part, Burst):
            self.caption.set(f"設定波形  ·  {part.cycles} 周期  ·  正 / 逆 各 {part.on_us / 2:g} µs 通電")
            self.preview_info.set(f"半周期 {part.half_ticks / 2:g} µs   末尾 LOW {part.half_ticks / 2 - part.carriers * 50:g} µs   キャリア 20 kHz")
        else:
            self.caption.set(f"{self.index + 1}/{len(self.segments)}   {part.frequency:.2f} Hz  ·  {part.cycles} 周期  ·  Duty {part.duty}%")
            self.preview_info.set(f"正・逆 各 {part.half_us} µs（末尾 {GAP_US} µs は両入力 LOW）  ·  キャリア 20 kHz")
        if width < 20 or height < 20:
            return
        center = height / 2
        canvas.create_line(0, center, width, center, fill="#526379")
        level = burst_levels(part) if isinstance(part, Burst) else part.level(np.arange(2 * part.half_us))
        edges = np.flatnonzero(np.diff(level, prepend=0, append=0))
        for a, b in zip(edges[::2], edges[1::2]):
            y = center - int(level[a]) * height * .29
            canvas.create_rectangle(a * width / len(level), center, max(a * width / len(level) + 1, b * width / len(level)), y,
                                    fill=self.aqua if level[a] > 0 else self.amber, outline="")
        canvas.create_text(6, 3, text="+  AIN1", fill=self.aqua, anchor="nw")
        canvas.create_text(width - 6, height - 3, text="−  AIN2", fill=self.amber, anchor="se")

    def listen(self):
        if not self.app.preview.get() or self.blocked():
            return
        self.silence()
        self.update()
        if not self.segments:
            return
        import winsound
        temp = TemporaryDirectory(prefix="h1-preview-")
        path = Path(temp.name) / "h1.wav"
        try:
            with wave.open(str(path), "wb") as audio:
                audio.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
                audio.writeframes(reference_pcm(self.segments).tobytes())
            winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        except (RuntimeError, OSError) as exc:
            temp.cleanup()
            self.caption.set(str(exc))
            return
        self.playing = temp, monotonic(), self.segments
        self.app.refresh_controls()

    def silence(self):
        if self.playing:
            import winsound
            temp, _, _ = self.playing
            self.playing = None
            winsound.PlaySound(None, 0)
            temp.cleanup()
            self.app.refresh_controls()

    def poll(self):
        if self.playing:
            _, began, segments = self.playing
            elapsed = monotonic() - began
            for i, part in enumerate(segments):
                duration = part.duration_us / 1e6 if isinstance(part, Burst) else part.duration
                if elapsed < duration:
                    if self.segments is segments and self.index != i:
                        self.index = i
                        self.draw()
                    break
                elapsed -= duration
            else:
                self.silence()
        self.refresh()

    def save(self):
        pulse = None
        if self.app.preview.get():
            self.update()
            if not self.segments:
                return
            source, mode, parts, circuit = "PC preview", self.mode.get(), self.segments, self.circuit
            name = "H1_preview.csv"
        elif self.record:
            state, circuit = self.record
            if not circuit:
                circuit = ("",) * 5
            source = "H1 COMPLETE"
            if state.burst:
                mode, parts = FINITE, (state.burst,)
            else:
                mode, parts = "単発", ()
                pulse = ("逆方向" if state.reverse else "正方向", state.width)
            name = "H1_" + datetime.now().strftime("%Y%m%d_%H%M%S_%f.csv")
        else:
            return
        if circuit is None:
            self.caption.set("回路条件が無効です。計算値は保存できません")
            return
        path = filedialog.asksaveasfilename(defaultextension=".csv", initialfile=name)
        if path:
            try:
                save_evaluation(Path(path), mode, parts, self.rating.get(), self.memo.get(),
                                source=source, pulse=pulse, circuit=circuit)
                self.app.append_log(f"H1   {mode} 評価を保存しました")
            except OSError as exc:
                self.caption.set(str(exc))

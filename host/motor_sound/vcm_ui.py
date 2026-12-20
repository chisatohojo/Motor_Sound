"""H1 panel. Only the worker can issue real commands."""

from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import tkinter as tk
from tkinter import filedialog, ttk
import wave

import numpy as np

from .vcm_preview import MODES, GAP_US, reference_pcm, save_evaluation, sequence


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
        self.mode = tk.StringVar(parent, MODES[0])
        self.hz = tk.StringVar(parent, "100")
        self.end_hz = tk.StringVar(parent, "500")
        self.duty = tk.StringVar(parent, "50")
        self.rating = tk.StringVar(parent, "未評価")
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
        live = ttk.LabelFrame(parent, text="単発診断", padding=10)
        live.grid(row=1, column=0, sticky="nsew", padx=(0, 8))
        for var in (self.capability, self.output, self.detail, self.reason):
            ttk.Label(live, textvariable=var).pack(anchor="w", pady=2)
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
        ttk.Separator(live).pack(fill="x", pady=4)
        ttk.Label(live, text="VM  3.3 V     直列 150 Ω     巻線 約8 Ω\n直流定常の参考値  20.9 mA（計算）\n電流・温度・位置センサーなし",
                  style="Muted.TLabel").pack(anchor="w", pady=4)

        panel = ttk.LabelFrame(parent, text="PC プレビュー専用", padding=10)
        panel.grid(row=1, column=1, sticky="nsew")
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(2, weight=1)
        fields = ttk.Frame(panel)
        fields.grid(row=0, column=0, sticky="w")
        self.inputs = []
        for i, (label, var) in enumerate((("モード", self.mode), ("周波数 Hz", self.hz),
                                         ("終了 Hz", self.end_hz), ("Duty %", self.duty))):
            ttk.Label(fields, text=label).grid(row=0, column=i, padx=3, sticky="w")
            widget = (ttk.Combobox(fields, values=MODES, textvariable=var, width=11, state="readonly") if not i
                      else ttk.Entry(fields, textvariable=var, width=9))
            widget.grid(row=1, column=i, padx=3, sticky="w")
            self.inputs.append(widget)
        ttk.Label(panel, textvariable=self.caption).grid(row=1, column=0, sticky="w", pady=5)
        self.plot = tk.Canvas(panel, height=112, width=340, bg=background, highlightthickness=0)
        self.plot.grid(row=2, column=0, sticky="nsew")
        self.plot.bind("<Configure>", lambda _: self.draw())
        ttk.Label(panel, textvariable=self.preview_info, wraplength=490, style="Muted.TLabel").grid(
            row=3, column=0, sticky="w", pady=4)
        play = ttk.Frame(panel)
        play.grid(row=4, column=0, sticky="w")
        for i, (name, callback) in enumerate((("波形更新", self.update), ("PC 参考試聴", self.listen),
                                              ("試聴停止", self.silence), ("CSV 保存", self.save))):
            button = ttk.Button(play, text=name, command=callback)
            button.pack(side="left", padx=2)
            self.inputs.append(button)
        notes = ttk.Frame(panel)
        notes.grid(row=5, column=0, sticky="ew", pady=(6, 0))
        ttk.Label(notes, text="評価").pack(side="left")
        grade = ttk.Combobox(notes, textvariable=self.rating, values=("未評価", "良好", "普通", "要調整"),
                             state="readonly", width=8)
        grade.pack(side="left", padx=4)
        ttk.Label(notes, text="備考").pack(side="left")
        memo = ttk.Entry(notes, textvariable=self.memo)
        memo.pack(side="left", expand=True, fill="x", padx=3)
        self.inputs.extend((grade, memo))
        self.log_box = tk.Text(parent, height=3, bg=background, fg=ink, relief="flat", state="disabled",
                               font=("Yu Gothic UI", 9), padx=6, pady=3)
        self.log_box.grid(row=3, column=0, columnspan=2, sticky="ew")
        ttk.Label(parent, text="H1 通信ログ").grid(row=2, column=0, sticky="w", pady=(4, 2))
        self.update()

    @property
    def busy(self):
        return bool(self.pending or self.playing or (self.status and self.status.state != "idle"))

    def reset(self):
        self.silence()
        self.identity = self.status = self.pending = None
        self.last_signature = None
        self.capability.set("H1 未接続")

    def receive(self, data):
        self.pending = None
        if data:
            self.identity, self.status = data
            self.capability.set("FW 対応  ·  単発のみ")
        else:
            self.identity = self.status = None
            self.capability.set("H1 非対応  ·  FW 0.4.0 が必要です")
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
        signature = (preview, connected, blocked, state, self.pending, bool(self.playing))
        if self.last_signature == signature:
            return
        self.last_signature = signature
        armed = connected and state.state == "armed"
        ready = connected and not blocked and not self.pending
        if preview:
            self.capability.set("PC プレビュー  ·  実機出力なし")
        phase = state.state if connected else "idle"
        self.output.set({"idle": "H1 無効  ·  待機", "armed": "H1 有効  ·  単発受付中",
                         "waking": "H1 有効  ·  復帰待ち", "pulse": "H1 有効  ·  単発出力中"}[phase])
        self.detail.set(f"直近の指令  {'逆方向' if state.reverse else '正方向'}  {state.width} ms"
                        if connected else "駆動方向  —")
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
            reason = "単発ごとに H1 を有効化してください"
        elif armed:
            reason = "単発を1回受け付けます。終了後に自動解除します"
        else:
            reason = "出力中は追加の単発を受け付けません"
        self.lock.set(reason)
        for key, button in self.buttons.items():
            enabled = {"h1_arm": ready and phase == "idle" and not state.cooldown,
                       "forward": ready and armed, "reverse": ready and armed,
                       "h1_disarm": connected and self.busy, "h1_stop": connected and self.busy,
                       "emergency": True}[key]
            button.configure(state="normal" if enabled else "disabled")
        self.selector.configure(state="readonly" if ready and phase in ("idle", "armed") else "disabled")
        for widget in self.inputs:
            widget.configure(state=("readonly" if isinstance(widget, ttk.Combobox) else "normal")
                             if preview and not blocked else "disabled")
        if not preview:
            self.preview_info.set("上部の「プレビュー」をオンにすると波形設定と PC 試聴を利用できます")
            self.draw()
        elif not blocked:
            self.draw()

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
        if self.app.worker.submit(key, *args):
            self.pending = key
            self.refresh()
            self.app.refresh_controls()
        else:
            self.lock.set("ほかの処理が完了してから操作してください")

    def update(self):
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
        if not self.segments:
            return
        canvas = self.plot
        canvas.delete("all")
        if not self.app.preview.get():
            self.caption.set("連続駆動・交互駆動は PC 専用")
            return
        part = self.segments[self.index]
        width, height = canvas.winfo_width(), canvas.winfo_height()
        self.caption.set(f"{self.index + 1}/{len(self.segments)}   {part.frequency:.2f} Hz  ·  {part.cycles} 周期  ·  Duty {part.duty}%")
        self.preview_info.set(f"正・逆 各 {part.half_us} µs（末尾 {GAP_US} µs は両入力 LOW）  ·  キャリア 20 kHz")
        if width < 20 or height < 20:
            return
        center = height / 2
        canvas.create_line(0, center, width, center, fill="#526379")
        t = np.arange(2 * part.half_us)
        level = part.level(t)
        edges = np.flatnonzero(np.diff(level, prepend=0, append=0))
        for a, b in zip(edges[::2], edges[1::2]):
            y = center - int(level[a]) * height * .29
            canvas.create_rectangle(a * width / len(t), center, max(a * width / len(t) + 1, b * width / len(t)), y,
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
                if elapsed < part.duration:
                    if self.segments is segments and self.index != i:
                        self.index = i
                        self.draw()
                    break
                elapsed -= part.duration
            else:
                self.silence()
        self.refresh()

    def save(self):
        if not self.app.preview.get():
            return
        self.update()
        if not self.segments:
            return
        path = filedialog.asksaveasfilename(defaultextension=".csv", initialfile="H1_preview.csv")
        if path:
            try:
                save_evaluation(Path(path), self.mode.get(), self.segments, self.rating.get(), self.memo.get())
                self.caption.set("プレビュー評価を保存しました")
            except OSError as exc:
                self.caption.set(str(exc))

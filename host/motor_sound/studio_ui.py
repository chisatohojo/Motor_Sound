"""Independent Japanese offline Studio. Its audio paths never use the serial worker."""

from dataclasses import replace
from pathlib import Path
from queue import Empty, Queue
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic
import tkinter as tk
from tkinter import filedialog, ttk

from .audio_capture import endpoints
from .library import inspect_song
from .midi import read_midi
from .studio_analysis import MODELS, MODES, analyze, memory_available
from .studio_arrange import COUNTS, STYLES, arrange_studio, studio_profiles
from .studio_capture import record
from .studio_preview import TIMBRES, render
from .studio_project import export, read_project, write_project
from .studio_structure import assist, structure
from .transcription import Estimate


class StudioPanel:
    def __init__(self, app, parent, background):
        self.app, self.parent, self.background = app, parent, background
        self.results = Queue()
        self.job, self.playing, self.capture_status, self.progress_status = None, None, None, None
        self.root = app.profile_path.parent / "studio"
        self.source, self.reference, self.recording = None, None, None
        self.analysis, self.arrangement, self.summary, self.alignment, self.export_dir = (None,) * 5
        self.arrangements = {}
        self.devices = ()
        self.mode = tk.StringVar(parent, "HIGH")
        self.model = tk.StringVar(parent, "Basic Pitch")
        self.device = tk.StringVar(parent, "CPU")
        self.style, self.count = tk.StringVar(parent, "AUTO"), tk.StringVar(parent, "3")
        self.trim, self.cursor = tk.BooleanVar(parent), tk.DoubleVar(parent)
        self.timbre = tk.StringVar(parent, TIMBRES[-1])
        self.listen_to = tk.StringVar(parent, "専用 MIDI")
        self.progress = tk.DoubleVar(parent)
        self.input_name = tk.StringVar(parent, "音声ファイル未選択")
        self.reference_name = tk.StringVar(parent, "参考 MIDI なし")
        self.status = tk.StringVar(parent, "音声ファイルを選択するか、録音を開始してください")
        self.resources = tk.StringVar(parent)
        self._build()
        self.parent.after(80, self.poll)

    def _build(self):
        parent = self.parent
        files = ttk.LabelFrame(parent, text="音声とプロジェクト", padding=6)
        files.pack(fill="x")
        for column, (text, action) in enumerate((("音声ファイル", self.choose_audio), ("参考 MIDI", self.choose_reference),
                                                 ("参考 MIDI 解除", self.clear_reference), ("プロジェクトを開く", self.open))):
            ttk.Button(files, text=text, command=action).grid(row=0, column=column, sticky="w", padx=3)
        ttk.Label(files, textvariable=self.input_name, width=55).grid(row=1, column=0, columnspan=2, sticky="w")
        ttk.Label(files, textvariable=self.reference_name, width=42).grid(row=1, column=2, columnspan=2, sticky="w")
        capture = ttk.Frame(files)
        capture.grid(row=2, column=0, columnspan=4, sticky="ew", pady=(5, 0))
        self.endpoint = ttk.Combobox(capture, state="readonly", width=22, values=("既定の再生デバイス",))
        self.endpoint.current(0)
        self.endpoint.pack(side="left", padx=3)
        for text, action in (("一覧更新", self.scan), ("録音開始…", self.start_record), ("録音停止・保存", self.stop_record)):
            ttk.Button(capture, text=text, command=action).pack(side="left", padx=3)
        ttk.Checkbutton(capture, text="前後の無音を除く", variable=self.trim).pack(side="left", padx=4)
        config = ttk.LabelFrame(parent, text="採譜と編曲", padding=6)
        config.pack(fill="x", pady=4)
        for i, (label, var, values) in enumerate((("解析", self.mode, MODES), ("モデル", self.model, MODELS),
                                                ("実行環境", self.device, ("CPU", "CUDA")),
                                                ("台数", self.count, COUNTS), ("スタイル", self.style, STYLES))):
            ttk.Label(config, text=label).grid(row=0, column=i, sticky="w", padx=3)
            ttk.Combobox(config, state="readonly", textvariable=var, values=values,
                         width=(5 if label == "台数" else 12)).grid(row=1, column=i, sticky="w", padx=3)
        for i, (text, action) in enumerate((("解析開始・再開", self.start_analysis), ("再編曲", self.rearrange),
                                             ("キャンセル", self.cancel), ("モーター設定", self.show_profiles))):
            ttk.Button(config, text=text, command=action).grid(row=2, column=i, sticky="w", padx=3, pady=(5, 0))
        ttk.Label(parent, textvariable=self.status, wraplength=950).pack(anchor="w")
        ttk.Progressbar(parent, maximum=1, variable=self.progress).pack(fill="x")
        ttk.Label(parent, textvariable=self.resources, style="Muted.TLabel").pack(anchor="w")
        self.graph = tk.Canvas(parent, height=150, bg=self.background, highlightthickness=0)
        self.graph.pack(fill="both", expand=True, pady=4)
        self.graph.bind("<Configure>", lambda event: self.draw())
        playback = ttk.Frame(parent)
        playback.pack(fill="x")
        ttk.Combobox(playback, state="readonly", textvariable=self.listen_to, values=("元音源", "採譜 MIDI",
                     "補正済み MIDI", "専用 MIDI"), width=14).pack(side="left", padx=3)
        ttk.Combobox(playback, state="readonly", textvariable=self.timbre, values=TIMBRES, width=16).pack(side="left", padx=3)
        ttk.Button(playback, text="比較試聴", command=self.listen).pack(side="left", padx=3)
        ttk.Button(playback, text="試聴停止", command=self.stop_playback).pack(side="left", padx=3)
        self.seek = ttk.Scale(playback, from_=0, to=1, variable=self.cursor, command=lambda _: self.draw())
        self.seek.pack(fill="x", expand=True, side="left", padx=4)
        targets = ttk.Frame(parent)
        targets.pack(fill="x", pady=(4, 0))
        for text, action in (("選択台数を保存", lambda: self.save(False)), ("全台数を保存", lambda: self.save(True)),
                             ("プレーヤー／ライブラリへ", self.register)):
            ttk.Button(targets, text=text, command=action).pack(side="left", padx=3)
        self.log = tk.Text(parent, height=3, wrap="word", state="disabled", font=("Yu Gothic UI", 9),
                           bg=self.background, fg="#dae7f3", relief="flat", padx=6, pady=3)
        self.log.pack(fill="x", pady=(5, 0))

    @property
    def audio_busy(self):
        return self.playing is not None or (self.job is not None and self.job[0] in ("record", "listen"))

    @property
    def other_audio(self):
        return any(panel.busy or panel.closing_session for panel in (self.app.audio_panel, self.app.ai_panel))

    def message(self, text):
        self.status.set(text)
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        if int(self.log.index("end-1c").split(".")[0]) > 120:
            self.log.delete("1.0", "2.0")
        self.log.see("end")
        self.log.configure(state="disabled")

    def launch(self, kind, call):
        if self.job is not None:
            self.status.set("現在の処理が終わるまでお待ちください")
            return
        cancel = Event()
        self.job = kind, cancel
        self.app.refresh_controls()

        def worker():
            try:
                self.results.put((kind, call(cancel), None))
            except InterruptedError:
                self.results.put((kind, None, "キャンセルしました。完了済みの解析区間は再開に使えます"))
            except Exception as exc:
                self.results.put((kind, None, str(exc)))
        Thread(target=worker, name=f"studio-{kind}").start()

    def scan(self):
        self.launch("devices", lambda cancel: endpoints()[0])

    def choose_audio(self):
        if self.job:
            return
        path = filedialog.askopenfilename(filetypes=(("音声", "*.wav *.flac *.mp3 *.ogg *.aiff"), ("すべて", "*.*")))
        if path:
            self.set_source(Path(path))

    def set_source(self, path):
        self.stop_playback()
        self.source = path
        self.input_name.set(path.name)
        self.analysis = self.arrangement = self.summary = self.alignment = self.export_dir = None
        self.arrangements.clear()
        self.cursor.set(0)
        self.draw()

    def choose_reference(self):
        if self.job:
            return
        path = filedialog.askopenfilename(filetypes=(("MIDI", "*.mid *.midi"),))
        if path:
            self.reference = Path(path)
            self.reference_name.set(self.reference.name)

    def clear_reference(self):
        if not self.job:
            self.reference = None
            self.reference_name.set("参考 MIDI なし")

    def _allows_audio(self):
        if self.other_audio or self.app.hdd.busy or self.app.diagnostic_running or self.app.frame.state in ("playing", "buffering"):
            self.message("他の音声取得または演奏を停止してください")
            return False
        return True

    def start_record(self):
        if self.job or not self._allows_audio():
            return
        self.stop_playback()
        value = filedialog.asksaveasfilename(defaultextension=".wav", filetypes=(("可逆 WAV", "*.wav"),))
        if not value:
            return
        target = Path(value)
        selected, trim, stop = self.endpoint.current(), self.trim.get(), Event()
        endpoint = self.devices[selected - 1] if selected > 0 else None
        self.recording = stop
        self.capture_status = None
        self.message("デスクトップ音声を録音中…")

        def capture(cancel):
            status = record(target, endpoint, stop, cancel, lambda s: setattr(self, "capture_status", s), trim=trim)
            return target, status
        self.launch("record", capture)

    def stop_record(self):
        if self.recording:
            self.recording.set()

    def settings(self):
        return dict(mode=self.mode.get(), model=self.model.get(), device=self.device.get(),
                    style=self.style.get(), count=int(self.count.get()), reference=str(self.reference or ""))

    def start_analysis(self):
        if self.job or not self.source:
            return
        path, settings, reference = self.source, self.settings(), self.reference
        profiles = self.app.profiles
        self.progress.set(0)
        self.message("音声を解析中…")

        def compute(cancel):
            result = analyze(path, self.root / "cache", settings["mode"], settings["model"], settings["device"],
                             cancel.is_set, lambda p, elapsed: setattr(self, "progress_status", (p, elapsed)))
            alignment = None
            if reference:
                song = read_midi(reference)
                score = tuple(Estimate(n.start_us / 1e6, n.end_us / 1e6, n.number, 1, 1) for n in song.notes
                              if not n.percussion)
                corrected, alignment = assist(result.corrected, score, cancel.is_set)
                result = replace(result, corrected=corrected)
            if cancel.is_set():
                raise InterruptedError
            write_project(self.root / "last-project.json", result, path, settings)
            summary = structure(result.corrected, result.duration)
            chosen = arrange_studio(result.corrected, result.duration, studio_profiles(profiles, settings["count"]),
                                    settings["style"], cancel=cancel.is_set)
            return result, chosen, summary, alignment, (settings["count"], settings["style"], profiles)
        self.launch("analysis", compute)

    def rearrange(self):
        if self.analysis is None or self.job:
            return
        analysis = self.analysis
        key = (int(self.count.get()), self.style.get(), self.app.profiles)
        if key in self.arrangements:
            self.arrangement = self.arrangements[key]
            self.draw()
            return
        count, style, profiles = key
        self.launch("arrange", lambda cancel: (key, arrange_studio(analysis.corrected, analysis.duration,
                    studio_profiles(profiles, count), style, cancel=cancel.is_set)))

    def show_profiles(self):
        self.app.tabs.select(3)

    def open(self):
        if self.job:
            return
        path = filedialog.askopenfilename(initialdir=self.root, filetypes=(("Studio プロジェクト", "*.json"),))
        if path:
            def load(cancel):
                source, settings, analysis = read_project(path)
                return source, settings, analysis, structure(analysis.corrected, analysis.duration)
            self.launch("project", load)

    def save(self, all_counts):
        if self.analysis is None or self.job:
            return
        selected = filedialog.askdirectory(title="Studio 出力フォルダー")
        if not selected:
            return
        target, settings, profiles = Path(selected), self.settings(), self.app.profiles
        names = ("analysis.json", "project.json", "original.mid", "corrected.mid", "notes.csv")
        if any((target / name).exists() for name in names) or any(target.glob("motor_*mg.*")):
            self.message("既存の Studio 成果物があるため、新しいフォルダーを選択してください")
            return
        analysis, source, summary, alignment = self.analysis, self.source, self.summary, self.alignment
        counts = COUNTS if all_counts else (settings["count"],)

        def save_files(cancel):
            export(target, analysis, source, settings, profiles, counts, settings["style"], summary, alignment,
                   cancel=cancel.is_set)
            return target
        self.launch("export", save_files)

    def register(self):
        count = int(self.count.get())
        if not self.export_dir or self.job or self.audio_busy:
            return
        path = self.export_dir / f"motor_{count}mg.mid"
        if not path.is_file():
            self.message("選択台数の専用 MIDI を先に保存してください")
            return
        if count > 4:
            self.message("5台以上は Studio 試聴と MIDI 出力専用です")
            return
        try:
            resolved, title, info = inspect_song(path)
            self.app.library.register(resolved, title, info)
            self.app.library_panel.save()
        except (OSError, ValueError) as exc:
            self.message(str(exc))
            return
        self.app.load(path)
        self.app.tabs.select(self.app.home)

    def listen(self):
        if self.job or self.analysis is None or not self._allows_audio():
            return
        self.stop_playback()
        start = self.cursor.get()
        duration, selection, timbre = self.analysis.duration, self.listen_to.get(), self.timbre.get()
        source = self.source if selection == "元音源" else None
        notes = self.analysis.original if selection == "採譜 MIDI" else self.analysis.corrected
        if selection == "専用 MIDI":
            key = (int(self.count.get()), self.style.get(), self.app.profiles)
            arrangement = self.arrangements.get(key)
            if not arrangement or not arrangement.tones:
                self.message("選択台数・スタイルで再編曲してください")
                return
            tones = arrangement.tones
        else:
            tones = ()

        def prepare(cancel):
            directory = TemporaryDirectory(prefix="motor-studio-")
            path = Path(directory.name) / "preview.wav"
            try:
                length = render(path, start, duration, timbre, source=source, notes=notes, tones=tones,
                                cancel=cancel.is_set)
                return directory, path, length, start
            except BaseException:
                directory.cleanup()
                raise
        self.launch("listen", prepare)

    def stop_playback(self):
        if self.playing is not None:
            import winsound

            directory, *_ = self.playing
            self.playing = None
            winsound.PlaySound(None, 0)
            directory.cleanup()
            self.app.refresh_controls()
        if self.job and self.job[0] == "listen":
            self.job[1].set()

    def cancel(self):
        self.stop_playback()
        if self.job:
            self.job[1].set()

    def draw(self):
        canvas = self.graph
        canvas.delete("all")
        w, h = canvas.winfo_width(), canvas.winfo_height()
        if not self.analysis and not self.capture_status:
            return
        if self.recording and self.capture_status:
            waveform = self.capture_status.waveform
            canvas.create_rectangle(8, 7, 8 + max(0, w - 16) * min(1, self.capture_status.peak), 15,
                                    fill="#63d9c3", outline="")
            for i, value in enumerate(waveform):
                x = i * w / max(1, len(waveform) - 1)
                canvas.create_line(x, h * .5, x, h * (.5 - .47 * value), fill="#63d9c3")
            return
        if not self.analysis:
            return
        limit = max(.01, self.analysis.duration)
        envelope = self.analysis.waveform
        for x in range(0, w, 2):
            if envelope:
                sample = min(1, envelope[min(len(envelope) - 1, x * len(envelope) // w)])
                canvas.create_line(x, 25 - 22 * sample, x, 25 + 22 * sample, fill="#63d9c3")
        tones = self.arrangement.tones if self.arrangement else ()
        shown = [(t.start_us / 1e6, t.end_us / 1e6, t.note, t.motor) for t in tones] if tones else [
            (n.start, n.end, n.note, 0) for n in self.analysis.corrected]
        if shown:
            low, high = min(n[2] for n in shown), max(n[2] for n in shown)
            stride = max(1, (len(shown) + 4999) // 5000)
            palette = ("#68dace", "#f0b45b", "#e187af", "#77a9f5", "#8cd07d")
            for start, end, note, lane in shown[::stride]:
                y = h - 5 - (note - low) * max(0, h - 57) / max(1, high - low)
                canvas.create_line(start / limit * w, y, max(start / limit * w + 2, end / limit * w), y,
                                   fill=palette[lane % len(palette)], width=2)
        cursor = self.cursor.get() / limit * w
        canvas.create_line(cursor, 0, cursor, h, fill="#f8fafc", tags="cursor")

    def poll(self):
        if self.playing:
            _, ends, began, offset = self.playing
            now = monotonic()
            self.cursor.set(offset + min(now, ends) - began)
            self.graph.coords("cursor", self.cursor.get() * self.graph.winfo_width() / self.analysis.duration, 0,
                              self.cursor.get() * self.graph.winfo_width() / self.analysis.duration, self.graph.winfo_height())
            if now >= ends:
                self.stop_playback()
        if self.capture_status and self.recording:
            capture = self.capture_status
            self.status.set(f"録音 {capture.seconds:.1f} 秒   入力ピーク {capture.peak:.0%}   クリップ {capture.clipped}")
            self.draw()
        if self.progress_status:
            fraction, elapsed = self.progress_status
            self.progress_status = None
            available = memory_available()
            memory = f"   コミット余裕 {available / 1024**3:.1f} GiB" if available is not None else ""
            self.resources.set(f"{fraction:.0%}   経過 {elapsed:.1f} 秒   残り約 {elapsed * (1 / fraction - 1):.1f} 秒{memory}")
            self.progress.set(fraction)
        try:
            kind, value, error = self.results.get_nowait()
        except Empty:
            pass
        else:
            canceled = self.job[1].is_set()
            self.job = None
            if kind == "record":
                self.recording = self.capture_status = None
            if error:
                self.message(error)
            elif not canceled or kind == "record":
                self.complete(kind, value)
            elif kind == "listen":
                value[0].cleanup()
            self.app.refresh_controls()
        self.parent.after(80, self.poll)

    def complete(self, kind, value):
        if kind == "devices":
            self.devices = value
            self.endpoint.configure(values=("既定の再生デバイス", *(d.name for d in value)))
            self.endpoint.current(0)
        elif kind == "record":
            path, status = value
            self.set_source(path)
            self.message(f"録音を保存しました · {status.seconds:.1f} 秒 · クリップ {status.clipped}")
        elif kind == "analysis":
            self.analysis, self.arrangement, self.summary, self.alignment, key = value
            self.arrangements = {key: self.arrangement}
            self.seek.configure(to=self.analysis.duration)
            self.message(f"採譜 {len(self.analysis.corrected)} 音 · 編曲 {len(self.arrangement.tones)} 音 · {self.analysis.provider}")
            if self.summary.bpm is not None:
                self.message(f"テンポ候補 {self.summary.bpm:.0f} BPM · 調性候補 {'／'.join(self.summary.keys)}")
            if self.alignment:
                self.message(f"参考 MIDI 照合 {self.alignment.confidence:.0%} · {self.alignment.warning or '完了'}")
        elif kind == "project":
            source, settings, analysis, summary = value
            self.set_source(source)
            self.analysis, self.summary = analysis, summary
            self.seek.configure(to=analysis.duration)
            for name in ("mode", "model", "device", "style", "count"):
                if name in settings:
                    getattr(self, name).set(settings[name])
            self.reference = Path(settings["reference"]) if settings.get("reference") else None
            self.reference_name.set(self.reference.name if self.reference else "参考 MIDI なし")
            self.message("プロジェクトを開きました。再編曲できます")
        elif kind == "arrange":
            key, self.arrangement = value
            self.arrangements[key] = self.arrangement
            self.message(f"{key[0]}MG · {key[1]} · 採用 {len(self.arrangement.tones)} 音")
        elif kind == "export":
            self.export_dir = value
            self.message(f"保存しました · {value}")
        elif kind == "listen":
            import winsound

            directory, path, seconds, start = value
            try:
                winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
            except RuntimeError as exc:
                directory.cleanup()
                self.message(str(exc))
            else:
                now = monotonic()
                self.playing = directory, now + seconds, now, start
        self.draw()

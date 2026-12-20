import json
import threading
from collections import deque
from queue import Empty, Queue
from time import monotonic, sleep

from serial.tools import list_ports

from .ai_stream import AiOutput
from .audio_live import RealtimeOutput
from .device import DeviceError, NoCommunication, DIAG_FIRMWARE, REALTIME_FIRMWARE, connect
from .vcm import BridgeSession
from .diagnostics import audition_scale, hardware_test, require_idle, sweep
from .player import Player, capabilities

OPERATIONS = ("audition", "scale", "sweep", "diagnostic")


class Worker:
    """All COM I/O takes place on this thread, including diagnostics and cleanup."""

    def __init__(self, *, connector=connect, ports=list_ports.comports):
        self.messages = Queue()
        self._ratings = Queue()
        self._rating_token = None
        self._jobs = deque()
        self._operation = False
        self._guard = threading.Lock()
        self._cancel = threading.Event()
        self.closed = threading.Event()
        self.connector, self.ports = connector, ports
        self.player = Player(self.log)
        self.play_token = None
        self.realtime = None
        self.bridge = None
        self._h1_pending = False
        self.preview = False
        self.connected_port = None
        self._firmware_alerts = None
        self._firmware_boot = None
        self.thread = threading.Thread(target=self._run, name="motor-sound-com", daemon=True)
        self.thread.start()

    def emit(self, kind, data):
        self.messages.put((kind, data))

    def log(self, message):
        self.emit("log", str(message))

    def submit(self, job, *args):
        with self._guard:
            if self.closed.is_set():
                return False
            if job in ("h1_arm", "h1_pulse", "h1_tone"):
                if (self._h1_pending or self._operation or self._jobs or self.preview
                        or self.realtime is not None or self.player.window is not None):
                    return False
                self._h1_pending = True
            elif job in ("h1_stop", "h1_disarm"):
                self._jobs = deque(entry for entry in self._jobs if entry[0] not in ("h1_arm", "h1_pulse", "h1_tone"))
                self._h1_pending = False
            elif job in ("play", "pause", "seek", "speed", "ai_start", "realtime_start", *OPERATIONS):
                if self._h1_pending or (self.bridge and self.bridge.active):
                    return False
            if job in ("close", "mode", "disconnect", "stop"):
                self._h1_pending = False
            if job in OPERATIONS and (self._operation or any(item[0] in OPERATIONS for item in self._jobs)):
                return False
            if job == "close":
                self._jobs.clear()
            elif job in ("stop", "mode", "disconnect"):
                preserved = {"load", "loop", "mode"} if job == "stop" else {"load", "loop"}
                self._jobs = deque(entry for entry in self._jobs if entry[0] in preserved)
            if job in ("stop", "close", "mode", "disconnect", "connect", "load", "pause", "seek", "speed"):
                self._cancel.set()
            if job in ("stop", "close", "mode", "disconnect"):
                self._jobs.appendleft((job, args))
            else:
                self._jobs.append((job, args))
            return True

    def rating(self, token, value, notes):
        with self._guard:
            if token is None or token is not self._rating_token or self._cancel.is_set():
                return False
            self._rating_token = None
            self._ratings.put((value, notes))
            return True

    def _checkpoint(self):
        if self._cancel.is_set():
            raise InterruptedError

    def _open(self, port):
        self._disconnect()
        device = self.connector(port, None)
        self.player.device = device
        device.checkpoint = self._checkpoint
        self.connected_port = getattr(device.wire, "port", port or "Pico 2")
        try:
            self.player.caps = capabilities(device)
            if device.version.firmware in DIAG_FIRMWARE:
                self._firmware_boot = json.loads(device.command("DIAG"))["boot_id"]
        except DeviceError as exc:
            raise DeviceError(f"FW {device.version.firmware} · {exc}") from exc
        except (ValueError, KeyError, TypeError) as exc:
            raise DeviceError("DIAG 応答が不正です。") from exc
        bridge = BridgeSession(device, self.emit, self.log)
        if bridge.probe():
            self.bridge = bridge
        self.log(f"{self.connected_port} 接続 · FW {device.version.firmware}")
        self.emit("connection", (self.connected_port, device.version.firmware, self.player.caps.channels))
        self.emit("h1", (bridge.identity, bridge.status) if self.bridge else None)

    def _disconnect(self, *, stopped=False):
        self.bridge = None
        self._end_realtime()
        self.play_token = None
        device = self.player.device
        try:
            if device:
                try:
                    if not stopped:
                        self.player.halt(emergency=True)
                finally:
                    device.wire.close()
        finally:
            self.player.device = self.player.caps = None
            self.connected_port = None
            self._firmware_alerts = None
            self._firmware_boot = None
            self.emit("connection", None)

    def _device(self):
        if self.preview or self.player.device is None:
            raise DeviceError("実機モードで対応する Pico に接続してください。")
        return self.player.device

    def _end_realtime(self, reason=None):
        if self.realtime is not None:
            output, self.realtime = self.realtime, None
            output.source.stop()
            self.emit("realtime", (output.source, reason))

    def _recover(self, job, args, cause):
        player = self.player
        device = player.device
        output = self.realtime
        stream = player.stream
        sid = getattr(output, "id", None) if output else getattr(stream, "id", None)
        source = output.source if output else args[0] if job in ("ai_start", "realtime_start") else None
        is_audio = source is not None
        is_ai = isinstance(output, AiOutput) or job == "ai_start"
        is_playback = is_audio or player.window is not None or job == "play"
        incident = str(cause)
        origin = "PC/USB" if isinstance(cause, NoCommunication) else "PC/PROTOCOL"
        if source is not None and getattr(source, "error", None) == incident:
            origin = getattr(source, "error_origin", "WASAPI")
        details = tuple(getattr(device, "trace", ()))

        # STOP takes precedence over status or diagnostic requests.
        self.play_token = None
        try:
            player.halt(emergency=True)
        except (DeviceError, OSError) as stop_error:
            self.log(f"後処理 STOP のエラー · {stop_error}")
            if device is not None and not device.synced:
                try:
                    device.stop()
                except (DeviceError, OSError) as fallback:
                    self.log(f"後処理 STOP の再送エラー · {fallback}")

        if is_playback:
            version = device.version.firmware if device and device.version else "不明"
            mode = "AI" if is_ai else "FFT" if is_audio else "MIDI"
            setting = (f"{getattr(source, 'mode', '')} delay={getattr(source, 'delay', '?')}s" if is_ai else
                       getattr(getattr(source, "settings", None), "mode", "") if is_audio else
                       f"{player.song_name} tempo={player.rate}%")
            channels = getattr(output, "channels", None) if is_audio else [p.id for p in player.profiles if p.enabled]
            self.log(f"演奏診断 · mode={mode} {setting} channels={channels} FW={version} sid={sid} 直接検知={origin} {incident}")
            self.log("直近の送受信（停止処理前）\n" + "\n".join(details))
            first = origin if origin in ("WASAPI", "AI", "FFT") else "不明"
            if device and device.synced and version in DIAG_FIRMWARE:
                try:
                    diagnostic = json.loads(device.command("DIAG"))
                    fault = diagnostic.get("fault")
                    boot = getattr(self, "_firmware_boot", None)
                    same_boot = boot is None or diagnostic["boot_id"] == boot
                    if not same_boot:
                        self.log(f"Pico 再起動 · boot={diagnostic['boot']} · boot_id={boot}→{diagnostic['boot_id']}")
                    elif fault is not None and fault["sid"] == sid:
                        first = f"{fault['cause']} / {fault['error']}"
                    elif sid is not None and diagnostic["sid"] != sid:
                        self.log(f"Pico セッション不一致 · boot={diagnostic['boot']}, 現在 sid={diagnostic['sid']}")
                    elif diagnostic["state"] == "done":
                        self.log("Pico セッションは正常完了済みです")
                    if fault is not None and (not same_boot or fault["sid"] != sid):
                        diagnostic["fault"] = None
                    self.log("STOP 後 DIAG · " + json.dumps(diagnostic, ensure_ascii=False, separators=(",", ":")))
                except (DeviceError, ValueError, KeyError, TypeError, AttributeError, InterruptedError) as error:
                    self.log(f"STOP 後 DIAG 取得なし · {error}")
            self.log(f"初発理由 · {first}")

        self._end_realtime(("error", incident))
        if getattr(self, "bridge", None) and device and device.synced:
            try:
                self.bridge.refresh()
            except (DeviceError, OSError, InterruptedError):
                self.bridge = None
                self.emit("h1", None)
        self.log(f"異常 · {incident}")
        self.emit("error", incident)
        if job == "connect" or isinstance(cause, NoCommunication) or (device and not device.synced):
            self._disconnect(stopped=True)
        self.emit("operation", None)

    def _report(self, item):
        self.log(item)
        self.emit("diagnostic", str(item))

    def _review(self, device, output, reading):
        token = object()
        with self._guard:
            self._rating_token = token
        try:
            require_idle(device.status())
            self.emit("sweep_sample", (output, token, reading))
            next_status = device.clock() + 0.25
            while True:
                self._checkpoint()
                if device.clock() >= next_status:
                    require_idle(device.status())
                    next_status = device.clock() + 0.25
                try:
                    return self._ratings.get(timeout=0.04)
                except Empty:
                    pass
        finally:
            with self._guard:
                self._rating_token = None
                while not self._ratings.empty():
                    self._ratings.get_nowait()

    def _sweep(self, device, output, profile, frequencies, ms, rest_ms, rated):
        def progress(state, index, hz):
            self._checkpoint()
            self.emit("sweep_progress", (output, state, index, len(frequencies), hz))

        outcome = "complete"
        try:
            sweep(device, output, profile.id, frequencies, ms, rest_ms, profile.direction,
                  (lambda reading: self._review(device, output, reading)) if rated else None,
                  progress=progress)
        except (InterruptedError, KeyboardInterrupt):
            outcome = "cancelled"
            raise
        except (DeviceError, OSError, ValueError) as exc:
            outcome = str(exc)
            raise
        finally:
            self.emit("sweep_end", (output, outcome))

    def _handle(self, job, args):
        player = self.player
        if job.startswith("h1_"):
            if self.preview or self.bridge is None:
                self.emit("h1", None)
                return
            if self.realtime is not None or player.window is not None:
                self.log("H1   演奏中の操作を拒否しました")
                self.emit("h1", (self.bridge.identity, self.bridge.status))
                return
            self.bridge.operate(job, *args)
            return
        if self.realtime is not None and job in ("load", "play", "pause", "seek", "speed", *OPERATIONS):
            # These operations require an explicit STOP before changing the output owner.
            return
        if job == "mode":
            self._disconnect()
            player.stop()
            self.preview = args[0]
            self.emit("mode", self.preview)
            self.emit("operation", None)
        elif job == "ports" and not self.preview:
            self.emit("ports", tuple((port.device, port.description)
                                    for port in sorted(self.ports(), key=lambda port: port.device)))
        elif job == "connect" and not self.preview:
            self._open(args[0])
        elif job == "disconnect":
            self._disconnect()
            self.log("切断")
            self.emit("operation", None)
        elif job == "load":
            self.play_token = None
            player.load(*args)
        elif job == "play":
            player.play(self.preview)
            self.play_token = args[0] if args else None
        elif job in ("realtime_start", "ai_start"):
            source, profiles = args
            if source.cancelled.is_set() or self.realtime is not None:
                return
            device = self._device()
            if device.version.firmware not in REALTIME_FIRMWARE:
                raise DeviceError("リアルタイム演奏には FW 0.3.0、0.3.1、0.4.0、0.5.0 が必要です。")
            self.play_token = None
            player.stop(emergency=True)
            self._checkpoint()
            profiles = tuple(p for p in profiles if p.id <= player.caps.channels and p.enabled)
            if not profiles:
                raise DeviceError("リアルタイム演奏に使えるモーターがありません。")
            if job == "ai_start":
                self.realtime = AiOutput(device, source, profiles, player.caps)
            else:
                initial_error = device.status().last_error
                self.realtime = RealtimeOutput(device, source, profiles)
                self.realtime.initial_error = initial_error
            self.emit("realtime", (source, "充填中" if job == "ai_start" else "演奏中"))
        elif job == "pause":
            player.pause()
        elif job == "stop":
            self._end_realtime()
            self.play_token = None
            try:
                player.stop(emergency=True)
                if self.bridge:
                    self.bridge.refresh()
            finally:
                self.emit("operation", None)
        elif job == "seek":
            player.move(args[0])
        elif job == "speed":
            player._advance_position_only()
            player.move(player.position_us, rate=args[0])
        elif job == "loop":
            player.loop = args[0]
        elif job in OPERATIONS:
            self.play_token = None
            device = self._device()
            player.halt(emergency=True)
            self.emit("operation", job)
            original_log = device.log
            try:
                if job == "audition":
                    profile, hz, ms = args
                    device.direction(profile.id, profile.direction)
                    device.freq(profile.id, hz, ms)
                    self.log(device.wait_idle((profile.id,), ms))
                elif job == "scale":
                    audition_scale(device, args[0])
                elif job == "diagnostic":
                    device.log = lambda direction, line: self._report(f"{direction} {line}")
                    if args[0] in ("T13", "T14"):
                        profile = args[1]
                        ms = min(max(200, profile.min_ms), profile.max_ms)
                        device.direction(profile.id, profile.direction)
                        device.freq(profile.id, profile.preview_hz(50), ms)
                        self._report(device.wait_idle((profile.id,), ms))
                    elif args[0] in ("T15", "T16"):
                        audition_scale(device, args[1])
                    else:
                        hardware_test(device, args[0], self._report)
                    self.emit("diagnostic", f"{args[0]} の CLI 処理終了。観察結果を記録してください。")
                else:
                    self._sweep(device, *args)
            finally:
                try:
                    device.stop()
                except (DeviceError, OSError) as exc:
                    self.log(f"STOP 応答なし · {exc}")
                    if device.synced and not self._cancel.is_set():
                        raise
                finally:
                    device.log = original_log

    def _run(self):
        last_frame = 0.0
        next_alert = 0.0
        try:
            while True:
                job, args = None, ()
                with self._guard:
                    if self._jobs:
                        job, args = self._jobs.popleft()
                        if job in OPERATIONS:
                            self._operation = True
                        if not self._jobs:
                            self._cancel.clear()
                if job == "close":
                    break
                try:
                    if job is not None:
                        self._handle(job, args)
                    if self.bridge and not self._cancel.is_set() and not self.realtime and self.player.window is None:
                        self.bridge.service()
                    if self.realtime is not None and not self._cancel.is_set():
                        self.realtime.update()
                    frame = self.player.update() if not self._cancel.is_set() else None
                    if frame is not None and frame.state == "done" and self.play_token is not None:
                        self.emit("song_finished", self.play_token)
                        self.play_token = None
                    now = monotonic()
                    if frame is not None and now >= last_frame + 0.04:
                        self.emit("frame", frame)
                        last_frame = now
                    device = self.player.device
                    if not self._cancel.is_set() and device and now >= next_alert:
                        info = frame.channels if frame is not None else None
                        if self.player.stream is None and not isinstance(self.realtime, AiOutput):
                            info = device.status()
                        if info is not None:
                            alerts = (info.last_stop, info.last_error)
                            if self.realtime is not None and (info.last_stop in ("WATCHDOG", "TIMEOUT", "USB_LOST", "BUFFER")
                                                              or info.last_error not in ("NONE", self.realtime.initial_error)):
                                raise DeviceError(f"Pico が停止しました ({info.last_stop} / {info.last_error})")
                            if alerts != self._firmware_alerts:
                                if (info.last_stop in ("WATCHDOG", "TIMEOUT", "USB_LOST", "BUFFER")
                                        or info.last_error != "NONE"):
                                    self.log(f"Pico 状態 {info.last_stop} / {info.last_error}")
                                self._firmware_alerts = alerts
                        next_alert = now + 0.6
                except (InterruptedError, KeyboardInterrupt):
                    pass
                except (DeviceError, OSError, ValueError) as exc:
                    self._recover(job, args, exc)
                finally:
                    if job in ("h1_arm", "h1_pulse", "h1_tone"):
                        with self._guard:
                            self._h1_pending = False
                    if job in OPERATIONS:
                        with self._guard:
                            self._operation = False
                        self.emit("operation", None)
                if job is None:
                    sleep(0.012)
        finally:
            try:
                self._disconnect()
            except (DeviceError, OSError) as exc:
                self.log(f"終了時 STOP 応答なし · {exc}")
            self.closed.set()

import threading
from collections import deque
from queue import Empty, Queue
from time import monotonic, sleep

from serial.tools import list_ports

from .ai_stream import AiOutput
from .audio_live import RealtimeOutput
from .device import DeviceError, NoCommunication, connect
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
        self.preview = False
        self.connected_port = None
        self._firmware_alerts = None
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
        except DeviceError as exc:
            raise DeviceError(f"FW {device.version.firmware} · {exc}") from exc
        self.log(f"{self.connected_port} 接続 · FW {device.version.firmware}")
        self.emit("connection", (self.connected_port, device.version.firmware, self.player.caps.channels))

    def _disconnect(self):
        self._end_realtime()
        self.play_token = None
        device = self.player.device
        try:
            if device:
                try:
                    self.player.halt(emergency=True)
                finally:
                    device.wire.close()
        finally:
            self.player.device = self.player.caps = None
            self.connected_port = None
            self._firmware_alerts = None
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
            if device.version.firmware != "0.3.0":
                raise DeviceError("リアルタイム演奏には FW 0.3.0 が必要です。")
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
                job = None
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
                        if self.player.stream is None:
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
                    self._end_realtime(("error", str(exc)))
                    self.play_token = None
                    self.log(f"異常 · {exc}")
                    self.emit("error", str(exc))
                    device = self.player.device
                    try:
                        if job == "connect" or isinstance(exc, NoCommunication) or (device and not device.synced):
                            self._disconnect()
                        else:
                            self.player.halt(emergency=True)
                    except (DeviceError, OSError) as stop_error:
                        self.log(f"STOP 応答なし · {stop_error}")
                    self.emit("operation", None)
                finally:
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

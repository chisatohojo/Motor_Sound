from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from time import monotonic

from .arrangement import Arrangement, Tone
from .device import Device, DeviceError, Rejected, Status

LOOKAHEAD_MS = 750


@dataclass(frozen=True)
class Capability:
    api: int = 1
    channels: int = 2
    capacity: int = 128
    min_millihz: int = 50000
    max_millihz: int = 1000000
    max_note_ms: int = 5000
    lead_ms: int = 50
    prefill_ms: int = 100
    max_time_ms: int = 86400000


def capabilities(device: Device) -> Capability:
    try:
        values = [int(value) for value in device.command("CAPS").split()]
        cap = Capability(*values) if len(values) == 9 else None
    except Rejected as exc:
        raise DeviceError("MIDI バッファ対応ファームウェア (0.2.0 以降) が必要です。") from exc
    except ValueError as exc:
        raise DeviceError("CAPS 応答が不正です。") from exc
    if (cap is None or cap.api != 1 or not 1 <= cap.channels <= 32 or cap.capacity < cap.channels
            or not 0 < cap.min_millihz < cap.max_millihz or not 0 < cap.max_note_ms <= 5000
            or not 0 < cap.lead_ms < cap.max_time_ms or not 0 < cap.prefill_ms < cap.max_time_ms):
        raise DeviceError("ファームウェアの MIDI バッファ仕様に対応していません。")
    return cap


@dataclass(frozen=True)
class Event:
    at_ms: int
    duration_ms: int
    millihz: int
    tone: Tone


def limited_end(tone: Tone, rate: int, max_note_ms: int = Capability().max_note_ms) -> int:
    return min(tone.end_us, tone.start_us + min(tone.max_ms, max_note_ms) * rate * 10)


class Window:
    def __init__(self, arrangement: Arrangement, duration_us: int, origin_us: int,
                 rate: int, caps: Capability):
        if not 50 <= rate <= 200:
            raise ValueError("再生テンポは 50–200% に設定してください。")
        self.origin_us, self.rate = origin_us, rate
        unit = 10 * rate
        self.total_ms = max(1, (duration_us - origin_us + unit - 1) // unit)
        if self.total_ms > caps.max_time_ms:
            raise ValueError("この再生速度ではファームウェアの演奏時間上限を超えます。")
        self.truncated = self.too_short = 0
        events = []
        for tone in arrangement.tones:
            if origin_us >= tone.end_us:
                continue
            hz = round(tone.hz * 1000)
            if not 1 <= tone.motor <= caps.channels or not caps.min_millihz <= hz <= caps.max_millihz:
                raise ValueError("割り当てチャンネルまたは周波数が接続機器の範囲外です。")
            limit = min(tone.max_ms, caps.max_note_ms)
            end = limited_end(tone, rate, caps.max_note_ms)
            if end < tone.end_us:
                self.truncated += 1
            if end <= origin_us:
                continue
            start_ms = (max(tone.start_us - origin_us, 0) + unit // 2) // unit
            end_ms = (end - origin_us + unit // 2) // unit
            duration = min(end_ms - start_ms, limit)
            if duration < tone.min_ms:
                self.too_short += 1
                continue
            events.append(Event(start_ms, duration, hz, tone))
        self.events = tuple(sorted(events, key=lambda event: (event.at_ms, event.tone.motor)))
        lanes = defaultdict(list)
        for event in self.events:
            lanes[event.tone.motor].append(event)
        self.lanes = {motor: (tuple(event.at_ms for event in lane), lane) for motor, lane in lanes.items()}

    def sounding(self, position_ms: int) -> tuple[Event, ...]:
        active = []
        for starts, lane in self.lanes.values():
            index = bisect_right(starts, position_ms) - 1
            if index >= 0 and position_ms < lane[index].at_ms + lane[index].duration_ms:
                active.append(lane[index])
        return tuple(active)


@dataclass(frozen=True)
class BufferStatus:
    id: int
    state: str
    position: int
    horizon: int
    free: int


class Stream:
    def __init__(self, device: Device, window: Window, caps: Capability):
        self.device, self.window, self.caps = device, window, caps
        try:
            self.id = int(device.command("BEGIN"))
            if not 1 <= self.id <= 999999999:
                raise ValueError
        except ValueError as exc:
            raise DeviceError("BEGIN のセッション番号が不正です。") from exc
        self.status = BufferStatus(self.id, "filling", 0, 0, caps.capacity)
        self.cursor = self.horizon = 0
        self.free = caps.capacity
        self.started = self.sealed = False
        self.next_poll = 0.0
        self.next_channels = 0.0
        self.channels: Status | None = None

    def update(self) -> BufferStatus:
        device = self.device
        device.heartbeat_if_due()
        now = device.clock()
        if now >= self.next_poll:
            try:
                sid, state, position, horizon, free = device.command("BSTAT").split()
                status = BufferStatus(int(sid), state, int(position), int(horizon), int(free))
            except ValueError as exc:
                raise DeviceError("BSTAT 応答が不正です。") from exc
            if (status.id != self.id or not 0 <= status.free <= self.caps.capacity
                    or not 0 <= status.position <= self.window.total_ms
                    or not 0 <= status.horizon <= self.window.total_ms):
                raise DeviceError("Pico の演奏セッションまたはバッファ状態が不正です。")
            if status.state in ("fault", "stopped"):
                raise DeviceError(f"演奏バッファ停止 (sid={self.id}, BSTAT={status.state})。")
            if status.state not in ("filling", "armed", "running", "done"):
                raise DeviceError(f"Pico の演奏状態が不正です ({status.state})。")
            self.status, self.free = status, status.free
            self.next_poll = now + 0.06
        if self.status.state == "done":
            return self.status

        target = min(self.window.total_ms, self.status.position + max(LOOKAHEAD_MS, self.caps.prefill_ms))
        events = self.window.events
        for _ in range(8):
            if not self.free or self.cursor == len(events) or events[self.cursor].at_ms >= target:
                break
            event = events[self.cursor]
            device.heartbeat_if_due()
            device.command(f"ADD {self.id} {event.at_ms} {event.tone.motor} {event.millihz} {event.duration_ms}")
            self.cursor += 1
            self.free -= 1
        if self.cursor == len(events):
            if not self.sealed:
                device.command(f"END {self.id} {self.window.total_ms}")
                self.sealed = True
        elif not self.sealed:
            horizon = min(target, events[self.cursor].at_ms)
            if horizon > self.horizon:
                device.command(f"ADV {self.id} {horizon}")
                self.horizon = horizon
        if not self.started and (self.sealed or self.horizon >= target or not self.free):
            if not self.sealed and self.horizon < self.caps.prefill_ms:
                raise DeviceError("冒頭の音符密度が高く、必要な先行時間を確保できません。")
            device.command(f"START {self.id}")
            self.started = True
            self.next_channels = device.clock() + 0.5
        if self.started and device.clock() >= self.next_channels:
            device.heartbeat_if_due()
            self.channels = device.status()
            self.next_channels = device.clock() + 0.5
        return self.status


@dataclass(frozen=True)
class Frame:
    state: str
    position_us: int
    events: tuple[Event, ...] = ()
    channels: Status | None = None
    truncated: int = 0
    too_short: int = 0


class Player:
    def __init__(self, notify=lambda message: None, *, clock=monotonic):
        self.clock, self.notify = clock, notify
        self.device: Device | None = None
        self.caps: Capability | None = None
        self.content: Arrangement | None = None
        self.profiles = ()
        self.song_name = ""
        self.duration_us = self.position_us = 0
        self.rate = 100
        self.loop = False
        self.state = "idle"
        self.window: Window | None = None
        self.stream: Stream | None = None
        self.epoch = 0.0

    def load(self, content: Arrangement, duration_us: int, profiles, rate: int | None = None, song_name="") -> None:
        self.stop()
        self.content, self.duration_us, self.profiles = content, duration_us, profiles
        self.song_name = song_name
        if rate is not None:
            self.rate = rate

    def play(self, preview: bool) -> None:
        if self.state in ("playing", "buffering"):
            return
        if not self.content or not self.content.tones:
            raise ValueError("現在の割り当てで再生できる音符がありません。")
        if self.position_us >= self.duration_us:
            self.position_us = 0
        if not preview and (self.device is None or self.caps is None):
            raise DeviceError("MIDI 対応 Pico を接続するか、プレビューを選択してください。")
        self.window = Window(self.content, self.duration_us, self.position_us, self.rate,
                             Capability(channels=4) if preview else self.caps)
        if preview:
            self.epoch = self.clock()
            self.state = "playing"
        else:
            self.device.stop()
            for profile in self.profiles:
                if profile.enabled and any(event.tone.motor == profile.id for event in self.window.events):
                    self.device.direction(profile.id, profile.direction)
            self.stream = Stream(self.device, self.window, self.caps)
            self.state = "buffering"
        self.notify("プレビュー開始" if preview else "演奏バッファ準備を開始")

    def halt(self, *, emergency=False) -> None:
        had_stream = self.stream is not None
        self.window = self.stream = None
        self.state = "idle"
        if self.device is not None and (had_stream or emergency):
            self.device.stop()

    def stop(self, *, emergency=False) -> None:
        self.halt(emergency=emergency)
        self.position_us = 0
        if emergency:
            self.notify("STOP")

    def pause(self) -> None:
        if self.window is None:
            return
        self._advance_position_only()
        self.halt()
        self.state = "paused"
        self.notify("一時停止")

    def _advance_position_only(self):
        if self.window and self.stream is None:
            elapsed = int(max(0, self.clock() - self.epoch) * 1000)
            self.position_us = min(self.duration_us, self.window.origin_us + elapsed * self.rate * 10)

    def move(self, position_us: int, rate: int | None = None) -> None:
        running = self.window is not None
        preview = self.stream is None
        self.halt()
        self.position_us = min(max(0, position_us), self.duration_us)
        if rate is not None:
            self.rate = rate
        self.state = "paused" if self.position_us else "idle"
        if running and self.position_us < self.duration_us:
            self.play(preview)

    def update(self) -> Frame:
        if self.window is None:
            return Frame(self.state, self.position_us)
        window = self.window
        preview = self.stream is None
        if preview:
            elapsed = int(max(0, self.clock() - self.epoch) * 1000)
            done, status = elapsed >= window.total_ms, None
        else:
            buffer = self.stream.update()
            elapsed, done, status = buffer.position, buffer.state == "done", self.stream.channels
            if buffer.state == "running" and self.state == "buffering":
                self.notify("演奏開始")
            self.state = "playing" if buffer.state == "running" else "buffering"
        self.position_us = min(self.duration_us, window.origin_us + elapsed * self.rate * 10)
        if done:
            self.stream = self.window = None
            self.state, self.position_us = "done", self.duration_us
            self.notify("再生終了")
            if self.loop:
                self.position_us = 0
                self.play(preview)
            return Frame(self.state, self.position_us)
        sounding = window.sounding(elapsed) if self.state == "playing" else ()
        return Frame(self.state, self.position_us, sounding, status, window.truncated, window.too_short)

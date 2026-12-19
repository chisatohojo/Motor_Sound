"""Bounded audio history and immutable delayed performance events."""

from collections import deque
from dataclasses import dataclass, replace
from threading import Event, Lock, Thread
from time import monotonic, perf_counter, thread_time

import numpy as np

from .audio_capture import AudioError, loopback
from .music_voices import motor_arrangement
from .player import Capability, Window
from .transcription import BasicPitch, PRESETS, convert_rate

MAX_EVENTS = 4096


class AudioRing:
    def __init__(self, rate, seconds=11):
        self.rate = rate
        self.data = np.empty(round(rate * seconds), dtype=np.float32)
        self.tail = 0
        self.latest_at = 0.0
        self.sequence = 0
        self.lock = Lock()

    def add(self, sequence, data, captured):
        with self.lock:
            if sequence != self.sequence + 1 or len(data) > len(self.data):
                raise ValueError("音声入力のサンプルが欠落しました。")
            pos = self.tail % len(self.data)
            first = min(len(data), len(self.data) - pos)
            self.data[pos:pos + first] = data[:first]
            self.data[:len(data) - first] = data[first:]
            self.tail += len(data)
            self.latest_at = captured
            self.sequence = sequence

    def read(self, seconds):
        with self.lock:
            length = min(self.tail, round(seconds * self.rate), len(self.data))
            start = (self.tail - length) % len(self.data)
            first = min(length, len(self.data) - start)
            return self.tail - length, self.tail, np.concatenate((self.data[start:start + first],
                                                                 self.data[:length - first]))

    @property
    def position_ms(self):
        with self.lock:
            return self.tail * 1000 // self.rate


@dataclass(frozen=True)
class Scheduled:
    at: int
    channel: int
    mhz: int
    duration: int
    pitch: int


@dataclass(frozen=True)
class AiFrame:
    captured_ms: int
    finalized_ms: int
    inferred: tuple
    adopted: tuple
    latency_ms: float
    cpu_pct: float


class Timeline:
    def __init__(self):
        self.horizon = 0
        self.events = deque()
        self.recent = deque(maxlen=MAX_EVENTS)
        self.base = None
        self.queue_active = False
        self.lock = Lock()

    def arm(self, base, *, preview=False):
        with self.lock:
            self.base = base
            self.queue_active = not preview
            self.events.clear()

    def commit(self, horizon, events):
        with self.lock:
            if horizon < self.horizon:
                raise ValueError("音符の確定境界が逆行しました。")
            previous = None
            selected = []
            for entry in events:
                key = entry.at, entry.channel
                if not self.horizon <= entry.at < horizon or (previous is not None and key <= previous):
                    raise ValueError("音符の確定順序が不正です。")
                previous = key
                if self.queue_active and entry.at >= self.base:
                    selected.append(entry)
            if len(self.events) + len(selected) > MAX_EVENTS:
                raise ValueError("確定音符が転送上限を超えました。")
            self.events.extend(selected)
            self.recent.extend(events)
            self.horizon = horizon

    def pending(self):
        with self.lock:
            return self.horizon, tuple(self.events)

    def sent(self, count, *, discard_before=None):
        with self.lock:
            for _ in range(count):
                self.events.popleft()
            if discard_before is not None:
                while self.events and self.events[0].at < discard_before:
                    self.events.popleft()

    def history(self):
        with self.lock:
            return tuple(self.recent)


class Finalizer:
    def __init__(self, timeline):
        self.timeline = timeline
        self.ends = {}
        self.active = {}

    def update(self, origin_ms, horizon, arrangement, duration):
        window = Window(arrangement, round(duration * 1e6), 0, 100, Capability(channels=4))
        boundary = self.timeline.horizon
        self.active = {pitch: item for pitch, item in self.active.items() if item[1] > boundary - 130}
        confirmed = []
        previous = self.active.copy()
        for event in window.events:
            at = origin_ms + event.at_ms
            source_at = origin_ms + round(event.tone.source.start_us / 1000)
            ch, pitch = event.tone.motor, event.tone.source.number
            prior = previous.get(pitch)
            if not boundary <= at < horizon:
                continue
            # The same sustained onset may move slightly when the context window slides.
            if prior and (abs(source_at - prior[0]) < 90 or
                          (source_at < prior[1] - 65 and source_at <= boundary - 45)):
                continue
            if at < self.ends.get(ch, 0):
                continue
            end = at + event.duration_ms
            self.ends[ch] = end
            source_end = origin_ms + round(event.tone.source.end_us / 1000)
            self.active[pitch] = source_at, source_end
            confirmed.append(Scheduled(at, ch, event.millihz, event.duration_ms, pitch))
        self.timeline.commit(horizon, confirmed)
        return tuple(confirmed)


class AiSession:
    def __init__(self, endpoint, mode, delay, profiles, *, capture=loopback, model=BasicPitch):
        _, context, right = PRESETS[mode]
        if not max(2.5, right + .7) <= delay <= 12:
            raise ValueError(f"{mode} の遅延を {max(2.5, right + .7):g}〜12 秒に設定してください。")
        self.device, self.mode, self.delay, self.profiles = endpoint, mode, delay, profiles
        self.context, self.right, self.capture, self.model = context, right, capture, model
        self.timeline, self.ring = Timeline(), None
        self.cancelled, self.closed = Event(), Event()
        self.endpoint, self.latest, self.error = None, None, None
        self.error_origin = "AI"
        self.output = None
        self.armed_at = None
        self.thread = Thread(target=self._run, name="motor-sound-ai", daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        self.cancelled.set()

    def arm(self, *, preview=False):
        if self.ring is None or self.latest is None or self.cancelled.is_set() or self.error:
            raise ValueError("AI 採譜が準備できていません。")
        self.timeline.arm(self.ring.position_ms, preview=preview)
        self.armed_at = monotonic()

    def _run(self):
        pending = deque(maxlen=4)
        opening = Lock()

        def receive(block):
            try:
                if block.gap:
                    raise ValueError("音声入力のオーバーフローを検出しました。")
                if monotonic() - block.captured > .35:
                    raise ValueError("入力バッファの音声が古くなりました。")
                samples = np.frombuffer(block.pcm, np.float32).reshape(-1, self.endpoint.channels)
                self.ring.add(block.sequence, samples.mean(axis=1), block.captured)
            except Exception as exc:
                self.error_origin = "WASAPI"
                self.error = str(exc)

        def callback(block):
            with opening:
                if self.ring is None:
                    pending.append(block)
                else:
                    receive(block)

        try:
            engine = self.model()
            with self.capture(self.device, 40, callback) as (endpoint, active):
                with opening:
                    self.endpoint = endpoint
                    ring = self.ring = AudioRing(endpoint.rate)
                    for block in pending:
                        receive(block)
                self._infer(engine, ring, active)
        except InterruptedError:
            pass
        except Exception as exc:
            self.error_origin = "WASAPI" if isinstance(exc, AudioError) else "AI"
            self.error = str(exc) or type(exc).__name__
        finally:
            self.closed.set()

    def _infer(self, engine, ring, active):
        previous = 0
        finalizer = Finalizer(self.timeline)
        hop = round(ring.rate * .60)
        while not self.cancelled.is_set() and not self.error:
            if not active():
                raise AudioError("再生デバイスとの接続が切れました。")
            if self.armed_at and ring.latest_at and monotonic() - ring.latest_at > .85:
                raise AudioError("音声データが途切れたため演奏を停止しました。")
            if ring.tail - previous < hop:
                self.cancelled.wait(.015)
                continue
            start, tail, data = ring.read(self.context)
            if previous and tail - previous > ring.rate * 1.4:
                raise ValueError("AI 推論が入力に追いつきません。遅延を増やしてください。")
            previous = tail
            origin_ms = round(start * 1000 / ring.rate)
            captured_ms = tail * 1000 // ring.rate
            began = perf_counter()
            cpu = thread_time()
            mono = convert_rate(data, ring.rate)
            result = engine.transcribe(mono, self.mode, self.cancelled.is_set)
            duration = len(data) / ring.rate
            tagged, plan = motor_arrangement(result.notes, duration, self.profiles, self.mode)
            if self.cancelled.is_set():
                break
            horizon = max(0, captured_ms - round(self.right * 1000))
            finalizer.update(origin_ms, horizon, plan, duration)
            elapsed = (perf_counter() - began) * 1000
            absolute = tuple(replace(note, start=note.start + origin_ms / 1000,
                                     end=note.end + origin_ms / 1000) for note in tagged)
            self.latest = AiFrame(captured_ms, horizon, absolute, self.timeline.history(), elapsed,
                                  min(100.0, 100 * (thread_time() - cpu) / .60))

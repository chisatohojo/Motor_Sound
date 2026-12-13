"""Audio analysis thread and FW 0.3.0 output policy. No Tk or serial I/O in capture."""

import threading
from dataclasses import dataclass
from math import floor
from time import monotonic

from .audio_capture import LatestAudio, loopback
from .audio_pitch import Analyzer, cents
from .device import DeviceError
from .profiles import midi_hz

FRESH_SECONDS = 0.18
SETTLE_SECONDS = 0.020


@dataclass(frozen=True)
class Snapshot:
    analysis: object
    captured: float
    arrived: float
    analyzed: float


class AudioSession:
    def __init__(self, index, settings, *, capture=loopback):
        self.index, self.settings, self.capture = index, settings, capture
        self.latest = None
        self.error = None
        self.endpoint = None
        self.output = None
        self.cancelled = threading.Event()
        self.closed = threading.Event()
        self.dropped = 0
        self.thread = threading.Thread(target=self._run, name="motor-sound-audio", daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        self.cancelled.set()

    def _run(self):
        mailbox = LatestAudio()
        last = 0
        try:
            with self.capture(self.index, self.settings.hop_ms, mailbox.put) as (endpoint, active):
                self.endpoint = endpoint
                analyzer = Analyzer(endpoint.rate, endpoint.channels, self.settings)
                while not self.cancelled.is_set():
                    if not active():
                        raise RuntimeError("再生デバイスとの音声接続が切れました。")
                    block = mailbox.take()
                    if block is None:
                        self.cancelled.wait(0.005)
                        continue
                    if block.sequence != last + 1 or block.gap:
                        self.dropped += 1
                        self.latest = None
                        analyzer.reset()
                    last = block.sequence
                    if monotonic() - block.captured > FRESH_SECONDS:
                        raise RuntimeError("音声入力が遅延したため停止しました。")
                    result = analyzer.feed(block.pcm, block.captured)
                    if result is not None:
                        finished = monotonic()
                        if finished - block.captured > FRESH_SECONDS:
                            raise RuntimeError("音声解析が遅延したため停止しました。")
                        self.latest = Snapshot(result, block.captured, block.arrived, finished)
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__
        finally:
            self.latest = None
            self.closed.set()


@dataclass(frozen=True)
class Voice:
    channel: int
    pitch: object
    frequency: float


def _fits(pitch, profile, settings):
    shifts = sorted(range(-8, 9), key=lambda shift: (abs(shift - profile.octave_shift), abs(shift)))
    for shift in shifts if settings.octave else (0,):
        note = pitch.note + 12 * shift
        hz = (midi_hz(note) if settings.quantize and settings.mode != "SPECTRUM"
              else pitch.hz * 2 ** shift) * profile.pitch_factor
        if (profile.min_note <= note <= profile.max_note
                and profile.recommended_min_hz <= hz <= profile.recommended_max_hz
                and all(not low <= hz <= high for low, high in profile.avoid_hz)):
            return hz, abs(shift - profile.octave_shift)
    return None


def assign(pitches, profiles, settings, previous=None):
    profiles = tuple(profile for profile in profiles if profile.enabled)
    previous = previous or {}
    best = (0, float("-inf")), ()

    def search(index, remaining, voices, score):
        nonlocal best
        if index == len(pitches) or not remaining or len(voices) == settings.voices:
            if (len(voices), score) > best[0]:
                best = (len(voices), score), voices
            return
        pitch = pitches[index]
        for profile in remaining:
            fit = _fits(pitch, profile, settings)
            if fit is None:
                continue
            hz, shift = fit
            continuity = profile.id in previous and cents(previous[profile.id], hz) < 45
            band_cost = abs(profiles.index(profile) - pitch.band) if pitch.band >= 0 else 0
            score_here = 30 - index * 4 - shift * 5 + continuity * 12 - band_cost * 4
            search(index + 1, tuple(p for p in remaining if p.id != profile.id),
                   (*voices, Voice(profile.id, pitch, hz)), score + score_here)
        search(index + 1, remaining, voices, score)

    search(0, profiles, (), 0)
    return best[1]


@dataclass
class _Sound:
    hz: float
    deadline: float


class RealtimeOutput:
    """Use individual FREQ commands and same-direction DIR for selective release."""

    def __init__(self, device, source, profiles, *, clock=monotonic):
        self.device, self.source, self.clock = device, source, clock
        self.profiles = {p.id: p for p in profiles if p.enabled}
        self.sounding = {}
        self.last_frame = None
        self.last_step = None
        self.armed_at = clock()
        for profile in self.profiles.values():
            device.direction(profile.id, profile.direction)

    def update(self):
        if self.source.error:
            raise DeviceError(self.source.error)
        if self.source.cancelled.is_set() or self.source.closed.is_set():
            raise DeviceError("音声取得が終了しました。")
        now = self.clock()
        snapshot = self.source.latest
        if snapshot is None or snapshot.captured <= self.armed_at or now - snapshot.captured > FRESH_SECONDS:
            if self.sounding or now - self.armed_at > 0.7:
                raise DeviceError("新しい解析フレームが届かないため音声演奏を停止しました。")
            return
        if snapshot is not self.last_frame:
            self.last_frame = snapshot
            previous = {ch: tone.hz for ch, tone in self.sounding.items()}
            voices = assign(snapshot.analysis.stable, self.profiles.values(), self.source.settings, previous)
            desired = {voice.channel: voice.frequency for voice in voices}
            for ch in self.sounding.keys() - desired.keys():
                self.device.direction(ch, self.profiles[ch].direction)
                del self.sounding[ch]
            for ch, hz in desired.items():
                self._start_or_change(ch, hz, snapshot)
            self.source.output = (tuple((ch, tone.hz) for ch, tone in self.sounding.items()
                                        if self.clock() < tone.deadline), self.last_step)
        self.device.heartbeat_if_due()

    def _start_or_change(self, ch, hz, snapshot):
        now = self.clock()
        if self.source.cancelled.is_set() or now - snapshot.captured > FRESH_SECONDS:
            raise DeviceError("停止または解析フレームの期限切れです。")
        tone = self.sounding.get(ch)
        profile = self.profiles[ch]
        if tone is None:
            duration = profile.max_ms
            deadline = now + SETTLE_SECONDS + duration / 1000
        else:
            if cents(tone.hz, hz) < 45:
                return
            deadline = tone.deadline
            duration = floor((deadline - now - SETTLE_SECONDS) * 1000)
            if duration < profile.min_ms:
                return
        self.device.freq(ch, hz, duration)
        received = self.clock()
        self.last_step = (snapshot, now, received, received + SETTLE_SECONDS)
        self.sounding[ch] = _Sound(hz, deadline)
        return True

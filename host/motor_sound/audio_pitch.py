"""CPU-only streaming pitch estimation for the four desktop-audio modes."""

from dataclasses import dataclass
from math import log2
from time import perf_counter

import numpy as np

MODES = ("SPECTRUM", "MELODY", "POLY", "BAND")


@dataclass(frozen=True)
class PitchSettings:
    mode: str = "MELODY"
    window: int = 4096
    hop_ms: int = 20
    settle_ms: int = 40
    sensitivity: float = 1.0
    gate_db: float = -48.0
    confidence: float = 0.45
    voices: int = 3
    bands: tuple[float, float] = (220.0, 650.0)
    quantize: bool = True
    octave: bool = True

    def __post_init__(self):
        if (self.mode not in MODES or self.window not in (2048, 4096, 8192)
                or not 10 <= self.hop_ms <= 60 or not 0 <= self.settle_ms <= 200
                or not 0.25 <= self.sensitivity <= 4 or not -90 <= self.gate_db <= -12
                or not 0 <= self.confidence <= 1 or not 1 <= self.voices <= 4
                or not 85 < self.bands[0] < self.bands[1] < 3000):
            raise ValueError("音声解析設定が範囲外です。")


@dataclass(frozen=True)
class Pitch:
    hz: float
    confidence: float
    strength: float
    band: int = -1

    @property
    def note(self):
        return round(69 + 12 * log2(self.hz / 440))


@dataclass(frozen=True)
class Analysis:
    level_db: float
    spectrum: tuple[float, ...]
    waveform: tuple[float, ...]
    pitches: tuple[Pitch, ...]
    stable: tuple[Pitch, ...]
    elapsed_ms: float
    silent: bool


@dataclass
class _Track:
    pitch: Pitch
    began: float
    seen: float
    stable: bool = False


def cents(first, second):
    return abs(1200 * log2(first / second))


class Analyzer:
    def __init__(self, rate, channels, settings=PitchSettings()):
        self.rate, self.channels, self.settings = rate, channels, settings
        self.bin_hz = rate / settings.window
        self.window = np.hanning(settings.window).reshape(-1, 1)
        self.samples = np.empty((0, channels), dtype=np.float32)
        self.tracks = []

    def reset(self):
        self.samples = self.samples[:0].copy()
        self.tracks.clear()

    def feed(self, pcm, captured):
        began = perf_counter()
        data = np.frombuffer(pcm, dtype=np.float32).reshape(-1, self.channels)
        if not data.size:
            return None
        recent = data - np.mean(data, axis=0)
        level = float(20 * np.log10(max(float(np.sqrt(np.mean(recent ** 2))), 1e-5)))
        self.samples = np.concatenate((self.samples, data))[-self.settings.window:]
        if len(self.samples) < self.settings.window:
            return None
        samples = self.samples - np.mean(self.samples, axis=0)
        # Combining channel power avoids cancelling a stereo signal with opposite phase.
        power = np.mean(np.abs(np.fft.rfft(samples * self.window, axis=0)) ** 2, axis=1)
        amplitude = np.sqrt(power) * (4 / self.settings.window)
        spectrum = tuple(float(x) for x in 20 * np.log10(np.maximum(amplitude[:240], 1e-5)))
        waveform = tuple(float(x) for x in samples[::max(1, len(samples) // 160), 0])
        silent = level < self.settings.gate_db
        if silent:
            self.tracks.clear()
            pitches = stable = ()
        else:
            pitches = self._select(self._peaks(amplitude))
            stable = self._stabilize(pitches, captured)
        return Analysis(level, spectrum, waveform, pitches, stable,
                        (perf_counter() - began) * 1000, silent)

    def _peaks(self, values):
        low = max(2, round(70 / self.bin_hz))
        high = min(len(values) - 2, round(4800 / self.bin_hz))
        peak = np.flatnonzero((values[low:high] > values[low - 1:high - 1])
                              & (values[low:high] >= values[low + 1:high + 1])) + low
        order = peak[np.argsort(values[peak])[-32:][::-1]]
        if not len(order):
            return ()
        floor = max(float(np.median(values[low:high])), 1e-6)
        minimum = max(float(values[order[0]]) * 0.065, floor * 5) / self.settings.sensitivity
        pitches = []
        for bin_number in order:
            strength = float(values[bin_number])
            if strength < minimum:
                break
            left, middle, right = np.log(np.maximum(values[bin_number - 1:bin_number + 2], 1e-9))
            offset = 0.5 * (left - right) / (left - 2 * middle + right)
            hz = (bin_number + offset) * self.bin_hz
            confidence = min(1.0, max(0.0, log2(strength / floor) / 6))
            if confidence >= self.settings.confidence:
                pitches.append(Pitch(float(hz), confidence, strength))
        return tuple(pitches)

    def _select(self, peaks):
        settings = self.settings
        if settings.mode == "SPECTRUM":
            return peaks[:settings.voices]
        ranked = []
        for pitch in sorted(peaks, key=lambda p: p.hz):
            harmonics = [p for p in peaks if _harmonic(p.hz, pitch.hz)]
            if any(_harmonic(pitch.hz, base.hz) and (enough or
                   (pitch.hz / base.hz < 3.1 and pitch.strength < base.strength * 0.84))
                   for _, base, enough in ranked):
                continue
            score = pitch.strength + sum(p.strength / round(p.hz / pitch.hz) for p in harmonics)
            ranked.append((score, pitch, len(harmonics) >= 2))
        fundamentals = [pitch for _, pitch, _ in sorted(ranked, key=lambda item: -item[0])]
        if settings.mode == "MELODY":
            return tuple(fundamentals[:1])
        if settings.mode == "BAND":
            low, high = settings.bands
            bands = {}
            for pitch in fundamentals:
                band = 0 if pitch.hz < low else 1 if pitch.hz < high else 2
                bands.setdefault(band, Pitch(pitch.hz, pitch.confidence, pitch.strength, band))
            return tuple(bands.values())[:settings.voices]
        return tuple(fundamentals[:settings.voices])

    def _stabilize(self, pitches, now):
        available = self.tracks
        kept = []
        for pitch in pitches:
            near = [track for track in available if track.pitch.band == pitch.band
                    and cents(track.pitch.hz, pitch.hz) < (60 if track.stable else 42)]
            if near:
                track = min(near, key=lambda t: cents(t.pitch.hz, pitch.hz))
                available.remove(track)
                hz = 0.65 * track.pitch.hz + 0.35 * pitch.hz
                # Keep the prior semitone until an estimate has cleared its far edge.
                if self.settings.quantize and track.stable and cents(track.pitch.hz, pitch.hz) < 58:
                    if pitch.note != track.pitch.note:
                        hz = track.pitch.hz
                track.pitch = Pitch(hz, pitch.confidence, pitch.strength, pitch.band)
                track.seen = now
            else:
                track = _Track(pitch, now, now)
            track.stable |= (now - track.began) * 1000 >= self.settings.settle_ms - 0.001
            kept.append(track)
        linger = max(0.04, self.settings.hop_ms * 0.002)
        kept.extend(track for track in available if track.stable and now - track.seen < linger)
        self.tracks = kept
        stable = sorted((track for track in kept if track.stable), key=lambda track: -track.seen)
        limit = 1 if self.settings.mode == "MELODY" else self.settings.voices
        return tuple(track.pitch for track in stable[:limit])


def _harmonic(high, low):
    multiple = round(high / low)
    return 2 <= multiple <= 8 and cents(high, low * multiple) < 32

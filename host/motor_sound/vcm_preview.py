"""Finite H1 waveforms for PC simulation only, with no device dependency."""

import csv
from dataclasses import dataclass
from io import StringIO
from math import isfinite

import numpy as np

from .library import atomic_write
from .profiles import midi_hz

MODES = ("直接指定", "音階", "交互駆動", "打楽器", "スイープ")
CARRIER_US = 50
GAP_US = 50


@dataclass(frozen=True)
class Segment:
    hz: float
    half_us: int
    cycles: int
    duty: int
    percussion: bool = False

    @property
    def duration(self):
        return 2 * self.half_us * self.cycles / 1e6

    @property
    def frequency(self):
        return 500000 / self.half_us

    def level(self, micros):
        # Restart the same carrier phase for each half. One full coast interval
        # precedes every sign change, including the last edge of each segment.
        t = np.asarray(micros, dtype=np.int64)
        half = t // self.half_us
        local = t % self.half_us
        drive = ((t >= 0) & (half < 2 * self.cycles) & (local < self.half_us - GAP_US)
                 & ((local % CARRIER_US) * 100 < self.duty * CARRIER_US))
        return np.where(drive, 1 - 2 * (half % 2), 0)


def sequence(mode, hz, end_hz, duty):
    if mode not in MODES or not all(isfinite(f) and 10 <= f <= 1000 for f in (hz, end_hz)):
        raise ValueError("周波数は 10～1000 Hz で指定してください")
    if type(duty) is not int or not 1 <= duty <= 100:
        raise ValueError("Duty は 1～100% の整数です")
    if mode == "音階":
        pitches = tuple(midi_hz(n) for n in (60, 62, 64, 65, 67, 69, 71, 72))
    elif mode == "スイープ":
        pitches = np.geomspace(hz, end_hz, 12)
    else:
        pitches = (hz,)
    result = []
    for pitch in pitches:
        half = round(500000 / pitch)
        cycles = max(1, round(pitch * (.22 if len(pitches) > 1 else .8)))
        if mode == "交互駆動":
            cycles = 4
        if mode == "打楽器":
            cycles = 1
        result.append(Segment(float(pitch), half, cycles, duty, mode == "打楽器"))
    return tuple(result)


def reference_pcm(segments):
    """48 kHz audio illustration of the fundamental, without an ultrasonic carrier."""
    pieces = []
    for part in segments:
        t = np.arange(round(48000 * part.duration)) / 48000
        amplitude = np.minimum(1., np.minimum(t, part.duration - t) / min(.006, part.duration / 4))
        if part.percussion:
            amplitude *= np.exp(-3 * t / part.duration)
        signal = np.sin(t * 2 * np.pi * part.frequency)
        pieces.append((signal * amplitude * part.duty * 45).astype("<i2"))
    return np.concatenate(pieces)


def save_evaluation(path, mode, segments, rating, memo):
    output = StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(("source", "mode", "requested_hz", "simulated_hz", "cycles", "half_us", "carrier_hz",
                     "coast_us", "duty_percent", "vm_v", "series_ohm", "coil_ohm", "estimate_dc_ma", "rating", "memo"))
    if memo.lstrip().startswith(("=", "+", "-", "@")):
        memo = "'" + memo
    for segment in segments:
        writer.writerow(("PC preview", mode, segment.hz, segment.frequency, segment.cycles, segment.half_us,
                         1000000 // CARRIER_US, GAP_US, segment.duty, 3.3, 150, 8, round(3300 / 158, 3), rating, memo))
    atomic_write(path, output.getvalue().encode("utf-8-sig"))

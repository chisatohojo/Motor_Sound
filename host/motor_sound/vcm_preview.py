"""Finite H1 waveforms for PC simulation only, with no device dependency."""

import csv
from dataclasses import dataclass
from io import StringIO
from math import isfinite

import numpy as np

from .library import atomic_write
from .profiles import midi_hz
from .vcm import Burst

MODES = ("直接指定", "音階", "交互駆動", "打楽器", "スイープ")
CARRIER_US = 50
GAP_US = 50
NOTES = dict(zip(("C4", "D4", "E4", "F4", "G4", "A4", "B4", "C5"), (262, 294, 330, 349, 392, 440, 494, 523)))
RATINGS = ("動作不明", "無音", "音が聞こえる", "音程が分かる", "良好", "異音", "衝突")


def burst_levels(plan: Burst):
    ticks = np.arange(plan.duration_us * 2)
    half, local = np.divmod(ticks, plan.half_ticks)
    active = (local < plan.carriers * 100) & (local % 100 < plan.duty)
    return np.where(active, 1 - 2 * (half % 2), 0)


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
        duration = part.duration_us / 1e6 if isinstance(part, Burst) else part.duration
        t = np.arange(round(48000 * duration)) / 48000
        amplitude = np.minimum(1., np.minimum(t, duration - t) / min(.006, duration / 4))
        if isinstance(part, Segment) and part.percussion:
            amplitude *= np.exp(-3 * t / duration)
        signal = np.sin(t * 2 * np.pi * part.frequency)
        pieces.append((signal * amplitude * part.duty * 45).astype("<i2"))
    return np.concatenate(pieces)


def electrical(vm=3.3, series=300., coil=8.6):
    if (not all(isfinite(v) for v in (vm, series, coil)) or vm <= 0 or series < 0 or coil <= 0
            or not isfinite(series + coil)):
        raise ValueError("回路条件を確認してください")
    current = vm / (series + coil)
    power = current * current * series * 1000
    if not isfinite(current * 1000) or not isfinite(power):
        raise ValueError("回路条件を確認してください")
    return vm, series, coil, round(current * 1000, 3), round(power, 3)


def save_evaluation(path, mode, segments, rating, memo, *, source="PC preview", pulse=None, circuit=None):
    output = StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(("source", "mode", "requested_hz", "simulated_hz", "cycles", "half_us", "carrier_hz",
                     "coast_us", "duty_percent", "vm_v", "series_ohm", "coil_ohm", "estimate_dc_ma", "rating", "memo",
                     "duration_us", "command_on_us", "direction", "estimate_series_mw"))
    if memo.lstrip().startswith(("=", "+", "-", "@")):
        memo = "'" + memo
    *values, power = circuit or electrical()
    conditions = (*values, rating, memo)
    if pulse:
        direction, width = pulse
        writer.writerow((source, mode, "", "", "", "", "", "", 100, *conditions, width * 1000, width * 1000, direction, power))
    for segment in segments:
        if isinstance(segment, Burst):
            half = segment.half_ticks / 2
            gap = half - segment.carriers * CARRIER_US
            timing = (segment.duration_us, segment.on_us)
        else:
            half, gap, timing = segment.half_us, GAP_US, (round(segment.duration * 1e6), "")
        writer.writerow((source, mode, segment.hz, segment.frequency, segment.cycles, half,
                         1000000 // CARRIER_US, gap, segment.duty, *conditions, *timing, "", power))
    atomic_write(path, output.getvalue().encode("utf-8-sig"))

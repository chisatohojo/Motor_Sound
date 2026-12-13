"""Measure synthetic audio response. USB acknowledgement timing is simulated."""

import json
import sys
from dataclasses import replace
from pathlib import Path
from time import perf_counter, process_time, sleep
from types import SimpleNamespace
from threading import Event

import numpy as np

from motor_sound.audio_live import RealtimeOutput, Snapshot
from motor_sound.audio_pitch import Analyzer, PitchSettings, cents
from motor_sound.profiles import default_profiles

RATE, HOP = 48000, 960
USB_SECONDS = .002


def stats(values):
    return {key: round(float(value), 3) for key, value in (
        ("mean", np.mean(values)), ("median", np.median(values)),
        ("p95", np.percentile(values, 95)), ("max", max(values)))}


def synthetic(length, tones, *, offset=0):
    t = (np.arange(length) + offset) / RATE
    return np.asarray(sum(.22 * np.sin(2 * np.pi * hz * t) for hz in tones), dtype=np.float32)


def onset(window, hz, phase):
    settings = PitchSettings(window=window)
    analyzer = Analyzer(RATE, 1, settings)
    start = 5 * HOP + phase
    sound = np.concatenate((np.zeros(start, dtype=np.float32), synthetic(15 * HOP, [hz])))
    now = 0.0
    source = SimpleNamespace(latest=None, settings=settings, closed=Event(), cancelled=Event(), error=None)

    def serial(*_):
        nonlocal now
        now += USB_SECONDS

    board = SimpleNamespace(direction=lambda *_: None, freq=serial, heartbeat_if_due=lambda: None)
    profile = replace(default_profiles()[0], enabled=True)
    output = RealtimeOutput(board, source, (profile,), clock=lambda: now)
    first_pitch = None
    for i in range(0, len(sound) - HOP, HOP):
        sample_at = (i + HOP) / RATE
        result = analyzer.feed(sound[i:i + HOP].tobytes(), sample_at)
        if result is None:
            continue
        if result.pitches and first_pitch is None and cents(result.pitches[0].hz, hz) < 70:
            first_pitch = sample_at
        now = sample_at + result.elapsed_ms / 1000
        source.latest = Snapshot(result, sample_at, sample_at, now)
        output.update()
        if output.last_step:
            _, sent, ack, step = output.last_step
            start_at = start / RATE
            callback_ms = ((start // HOP + 1) * HOP / RATE - start_at) * 1000
            return (cents(result.stable[0].hz, hz), callback_ms,
                    (first_pitch - start_at) * 1000 - callback_ms,
                    (sample_at - first_pitch) * 1000, result.elapsed_ms,
                    (ack - sent) * 1000, (step - ack) * 1000, (step - start_at) * 1000)
    raise RuntimeError(f"No output for {hz} Hz with {window} samples")


def run(path):
    rows = {}
    labels = ("onset_error_cents", "capture_block_ms", "evidence_window_ms", "stabilization_ms",
              "analysis_cpu_wall_ms", "mock_usb_ms", "fw_pending_ms", "software_step_estimate_ms")
    for window in (2048, 4096, 8192):
        results = [onset(window, hz, phase) for hz in (110, 196, 262, 440, 880)
                   for phase in range(0, HOP, 160)]
        low = [Analyzer(RATE, 1, PitchSettings(window=window, settle_ms=0)).feed(
               synthetic(window, [hz], offset=phase).tobytes(), 0).stable[0].hz
               for hz in (82.41, 110, 146.83) for phase in range(0, HOP, 160)]
        original = np.repeat((82.41, 110, 146.83), HOP // 160)
        error = [cents(a, b) for a, b in zip(low, original)]
        rows[str(window)] = {**{name: stats(values) for name, values in zip(labels, zip(*results))},
                             "steady_low_error_cents": stats(error), "samples": len(results)}
    settings = PitchSettings(mode="POLY", voices=4, settle_ms=0)
    scores = []
    for notes in ((262, 440), (262, 330, 440), (196, 262, 330, 440), (196, 262, 330, 440, 554)):
        analyzer = Analyzer(RATE, 1, settings)
        result = analyzer.feed(synthetic(settings.window, notes).tobytes(), 0)
        scores.append({"expected_hz": notes, "found_hz": [round(p.hz, 2) for p in result.stable],
                       "recognized": sum(any(cents(p.hz, hz) < 20 for p in result.stable) for hz in notes)})
    t = np.arange(settings.window) / RATE
    harmonics = sum(amplitude * np.sin(2 * np.pi * 262 * h * t)
                    for h, amplitude in enumerate((.40, .24, .17, .11), 1)).astype(np.float32)
    false = 0
    for phase in range(12):
        result = Analyzer(RATE, 1, settings).feed(np.roll(harmonics, phase * 3).tobytes(), 0)
        false += sum(cents(pitch.hz, 262) > 30 for pitch in result.stable)
    analyzer = Analyzer(RATE, 1, settings)
    tone = synthetic(RATE, [196, 262, 330, 440])
    cpu_start, wall_start = process_time(), perf_counter()
    runtime = []
    for i in range(250):
        while (delay := wall_start + i * .020 - perf_counter()) > 0:
            sleep(delay)
        begin = (i % 50) * HOP
        result = analyzer.feed(tone[begin:begin + HOP].tobytes(), i * .02)
        if result:
            runtime.append(result.elapsed_ms)
    cpu = (process_time() - cpu_start) / (perf_counter() - wall_start) * 100
    report = dict(windows=rows, poly=scores, harmonic_false_notes=false, harmonic_trials=12,
                  paced_analysis_ms=stats(runtime), one_core_cpu_pct=round(cpu, 3), test_rate=RATE,
                  mock_reply_ms=USB_SECONDS * 1000, prebuffer_ms=0)
    path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    run(Path(sys.argv[1]))

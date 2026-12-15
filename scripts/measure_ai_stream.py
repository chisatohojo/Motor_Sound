"""Replay captured sample counts, real inference and the sliding commit boundary."""

import argparse
import json
from dataclasses import replace
from pathlib import Path
from time import perf_counter, process_time

import numpy as np

from evaluate_phase4d import compare, memory
from motor_sound.ai_live import Finalizer, Timeline
from motor_sound.midi import read_midi
from motor_sound.music_voices import motor_arrangement
from motor_sound.profiles import default_profiles
from motor_sound.transcription import BasicPitch, Estimate, PRESETS, RATE, open_audio


def replay(engine, samples, mode, duration=None):
    delay, context, right = PRESETS[mode]
    profiles = tuple(replace(p, enabled=p.id < 4) for p in default_profiles())
    timeline = Timeline()
    timeline.arm(0)
    finalizer = Finalizer(timeline)
    events, times, memory_points = [], [], []
    cycle = len(samples)
    step = round(.6 * RATE)
    virtual = len(samples) / RATE + right + 1 if duration is None else duration
    started = perf_counter()
    cpu = process_time()
    for tail in range(step, round(virtual * RATE) + 1, step):
        begin = max(0, tail - round(context * RATE))
        started_inference = perf_counter()
        if duration is None:
            chunk = samples[begin:tail] if begin < len(samples) else np.array([], dtype=np.float32)
            chunk = np.pad(chunk, (0, tail - begin - len(chunk)))
        else:
            first = begin % cycle
            length = tail - begin
            chunk = samples[first:first + length]
            if len(chunk) < length:
                chunk = np.concatenate((chunk, samples[:length - len(chunk)]))
        result = engine.transcribe(chunk, mode)
        _, plan = motor_arrangement(result.notes, result.duration, profiles, mode)
        end_ms = tail * 1000 // RATE
        committed = finalizer.update(round(begin * 1000 / RATE), max(0, end_ms - round(right * 1000)), plan, result.duration)
        if duration is None:
            events.extend(committed)
        _, pending = timeline.pending()
        timeline.sent(len(pending))  # The separate native simulation measures the serial ring and enqueue timing.
        times.append((perf_counter() - started_inference) * 1000)
        if len(times) == 2 or len(times) % 100 == 0:
            memory_points.append((round(tail / RATE, 3), *memory()))
    return events, dict(mode=mode, delay_s=delay, virtual_s=virtual, wall_s=perf_counter() - started,
                        steps=len(times), inference_ms=dict(mean=float(np.mean(times)), median=float(np.median(times)),
                        p95=float(np.percentile(times, 95)), max=max(times)), memory=memory_points,
                        cpu_pct_at_pace=100 * (process_time() - cpu) / virtual,
                        highest_retained_events=len(timeline.history()))


def main(root, path, long_run):
    engine = BasicPitch()
    if long_run:
        cases = ("piano_chords", "trio", "game", "rock_pop", "orchestra")
        samples = np.concatenate(tuple(open_audio(root / name / "mix.wav") for name in cases))
        _, report = replay(engine, samples, "MUSIC", 1800)
        report["cases"] = cases
        path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report))
        return
    output = {}
    for name in ("piano_chords", "trio", "game", "rock_pop", "orchestra"):
        samples = open_audio(root / name / "mix.wav")
        midi = read_midi(root / name / "reference.mid")
        reference = tuple(Estimate(n.start_us / 1e6, n.end_us / 1e6, n.number, 1, 1,
                                   {"tune": "melody", "bass": "bass"}.get(midi.tracks[n.track - 1], ""))
                          for n in midi.notes if not n.percussion)
        output[name] = {}
        for mode in PRESETS:
            events, report = replay(engine, samples, mode)
            planned = [Estimate(e.at / 1000, (e.at + e.duration) / 1000, e.pitch, 1, 1) for e in events]
            output[name][mode] = dict(report, motors=compare(reference, planned))
        print(name, {mode: round(row["motors"]["f1"], 3) for mode, row in output[name].items()}, flush=True)
    path.write_text(json.dumps(output, indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--long", action="store_true")
    args = parser.parse_args()
    main(args.root, args.output, args.long)

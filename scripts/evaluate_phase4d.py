"""Compare pitch and arrangement methods on a single shared corpus."""

import argparse
import json
import os
from dataclasses import replace
from pathlib import Path
from statistics import mean
from time import perf_counter, process_time

import numpy as np
import soundfile as sf

from motor_sound.arrangement import arrange
from motor_sound.audio_pitch import Analyzer, PitchSettings
from motor_sound.midi import read_midi
from motor_sound.music_voices import motor_arrangement
from motor_sound.player import Capability, Window
from motor_sound.profiles import default_profiles
from motor_sound.transcription import BasicPitch, Estimate, save_midi, open_audio


def fft(path, mode):
    data, rate = sf.read(path, dtype="float32", always_2d=True)
    step = round(rate * .020)
    engine = Analyzer(rate, data.shape[1], PitchSettings(mode=mode, voices=4))
    notes, active = [], {}
    for start in range(0, len(data) - step + 1, step):
        at = (start + step) / rate
        result = engine.feed(data[start:start + step].tobytes(), at)
        if result is None:
            continue
        found = {pitch.note: pitch for pitch in result.stable}
        for key in active.keys() - found.keys():
            began, peak = active.pop(key)
            notes.append(Estimate(began, at, key, peak.strength, peak.confidence))
        for key in found.keys() - active.keys():
            active[key] = at, found[key]
    notes.extend(Estimate(began, len(data) / rate, key, peak.strength, peak.confidence)
                 for key, (began, peak) in active.items())
    return tuple(sorted(notes, key=lambda n: (n.start, n.note)))


def compare(reference, predicted, *, tolerance=.05):
    hits, offsets, onsets, lengths = [], [], [], []
    unmatched = set(range(len(predicted)))
    for ref in sorted(reference, key=lambda n: n.start):
        candidates = [i for i in unmatched if predicted[i].note == ref.note
                      and abs(predicted[i].start - ref.start) <= tolerance]
        if candidates:
            i = min(candidates, key=lambda index: predicted[index].start)
            unmatched.remove(i)
            note = predicted[i]
            hits.append(ref)
            onsets.append(abs(note.start - ref.start))
            offsets.append(abs(note.end - ref.end))
            lengths.append(abs((note.end - note.start) - (ref.end - ref.start)))
    precision = len(hits) / max(1, len(predicted))
    recall = len(hits) / max(1, len(reference))
    expected_frames, found_frames = (frame_set(notes) for notes in (reference, predicted))
    return dict(precision=precision, recall=recall, f1=2 * len(hits) / max(1, len(reference) + len(predicted)),
                offset_f1=2 * sum(error <= max(.05, .2 * (ref.end - ref.start))
                                  for error, ref in zip(offsets, hits)) / max(1, len(reference) + len(predicted)),
                onset_ms=1000 * mean(onsets) if onsets else None, end_ms=1000 * mean(offsets) if offsets else None,
                duration_ms=1000 * mean(lengths) if lengths else None,
                frame_f1=2 * len(expected_frames & found_frames) / max(1, len(expected_frames) + len(found_frames)),
                false=len(unmatched), octave=sum(any(abs(ref.note - predicted[i].note) == 12
                                                     and abs(ref.start - predicted[i].start) <= tolerance
                                                     for ref in reference) for i in unmatched),
                retriggers=sum(any(ref.note == predicted[i].note and ref.start + tolerance < predicted[i].start
                                   < ref.end - .02 for ref in reference) for i in unmatched),
                melody=role_recall(reference, hits, "melody"), bass=role_recall(reference, hits, "bass"),
                peak=peak_voice_count(predicted))


def role_recall(reference, hits, name):
    total = sum(ref.voice == name for ref in reference)
    return sum(ref.voice == name for ref in hits) / total if total else None


def peak_voice_count(notes):
    edges = sorted((time, delta) for n in notes for time, delta in ((n.start, 1), (n.end, -1)))
    return max(np.cumsum([delta for _, delta in edges]), default=0).item() if edges else 0


def frame_set(notes):
    return {(i, n.note) for n in notes for i in range(round(n.start * 50), round(n.end * 50))}


def motor_report(directory, name, arrangement, duration, reference):
    window = Window(arrangement, round(duration * 1e6), 0, 100, Capability(channels=4))
    source_notes = tuple(Estimate(e.at_ms / 1000, (e.at_ms + e.duration_ms) / 1000, e.tone.source.number,
                                  1, 1) for e in window.events)
    lanes = {}
    with (directory / f"{name}-motor.csv").open("w", newline="", encoding="utf-8") as file:
        file.write("onset_ms,motor,source_note,assigned_note,step_hz,duration_ms,interval_ms\n")
        for event in window.events:
            tone = event.tone
            interval = event.at_ms - lanes.get(tone.motor, event.at_ms)
            file.write(f"{event.at_ms},{tone.motor},{tone.source.number},{tone.note},{tone.hz:.3f},"
                       f"{event.duration_ms},{interval}\n")
            lanes[tone.motor] = event.at_ms
    result = compare(reference, source_notes)
    result["octave_folds"] = sum(e.tone.note != e.tone.source.number for e in window.events)
    return result


def memory():
    if os.name != "nt":
        return None, None
    import ctypes
    from ctypes.wintypes import DWORD, HANDLE

    class Metrics(ctypes.Structure):
        _fields_ = [("size", DWORD), ("faults", DWORD), *((key, ctypes.c_size_t) for key in
                     ("peak_working", "working", "peak_paged", "paged", "peak_nonpaged", "nonpaged",
                      "virtual", "peak_virtual"))]

    api = ctypes.windll.psapi.GetProcessMemoryInfo
    api.argtypes = (HANDLE, ctypes.POINTER(Metrics), DWORD)
    data = Metrics(size=ctypes.sizeof(Metrics))
    current = ctypes.windll.kernel32.GetCurrentProcess
    current.restype = HANDLE
    if not api(current(), ctypes.byref(data), data.size):
        raise ctypes.WinError()
    return data.working / 2 ** 20, data.peak_working / 2 ** 20


def evaluate(root, output, selection):
    engine = BasicPitch()
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    profiles = tuple(replace(p, enabled=p.id < 4) for p in default_profiles())
    results = {}
    for item in manifest:
        name = item["case"]
        if selection and name not in selection:
            continue
        directory = root / name
        source = directory / "mix.wav"
        midi = read_midi(directory / "reference.mid")
        reference = tuple(Estimate(n.start_us / 1e6, n.end_us / 1e6, n.number, 1, 1,
                                   {"tune": "melody", "bass": "bass"}.get(midi.tracks[n.track - 1], ""))
                          for n in midi.notes if not n.percussion)
        samples = open_audio(source)
        seconds = len(samples) / 22050
        row = dict(split=item["split"], reference_notes=len(reference))
        row["reference_motor"] = motor_report(directory, "reference", arrange(midi, profiles),
                                              midi.duration_us / 1e6, reference)
        for mode in ("POLY", "MELODY", "STANDARD", "FAST", "MUSIC", "QUALITY"):
            cpu, wall = process_time(), perf_counter()
            notes = fft(source, mode) if mode in ("POLY", "MELODY") else engine.transcribe(samples, mode).notes
            wall_duration, cpu_duration = perf_counter() - wall, process_time() - cpu
            tagged, assigned = motor_arrangement(notes, seconds, profiles, mode if mode in ("MUSIC", "QUALITY") else "FAST")
            save_midi(directory / f"{mode}.mid", tagged)
            row[mode] = dict(transcription=compare(reference, notes),
                             motors=motor_report(directory, mode, assigned, seconds, reference),
                             elapsed_ms=wall_duration * 1000, cpu_pct=100 * cpu_duration / max(.001, wall_duration),
                             real_time_cpu_pct=100 * cpu_duration / seconds, peak_rss_mib=memory()[1])
        results[name] = row
        print(name, " ".join(f"{mode}={value['transcription']['f1']:.3f}" for mode, value in row.items()
                             if isinstance(value, dict) and "transcription" in value), flush=True)
    output.write_text(json.dumps(results, indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("cases", nargs="*")
    args = parser.parse_args()
    evaluate(args.root, args.output, args.cases)

"""Re-run the Phase 4D evaluation split and generate original Studio fixtures."""

import argparse
import json
from dataclasses import asdict, replace
from pathlib import Path
from time import perf_counter, process_time

import numpy as np
import soundfile as sf

from evaluate_phase4d import compare, memory
from motor_sound.arrangement import arrange
from motor_sound.midi import read_midi
from motor_sound.music_voices import as_song, motor_arrangement, voices
from motor_sound.profiles import default_profiles, midi_hz
from motor_sound.studio_analysis import analyze, harmonic
from motor_sound.studio_arrange import COUNTS, arrange_studio, studio_profiles
from motor_sound.studio_project import export
from motor_sound.studio_structure import assist, structure
from motor_sound.transcription import BasicPitch, Estimate, open_audio, save_midi


def reference_midi(path):
    song = read_midi(path)
    roles = {"tune": "melody", "melody": "melody", "bass": "bass", "countermelody": "countermelody"}
    return song, tuple(Estimate(n.start_us / 1e6, n.end_us / 1e6, n.number, 1, 1,
                                roles.get(song.tracks[n.track - 1], "harmony"))
                       for n in song.notes if not n.percussion)


def fixture(directory, index, seconds=8):
    directory.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(4529 + index)
    rate = 22050
    mix = np.zeros(rate * seconds, np.float32)
    notes = []
    canon = (62, 57, 59, 54, 55, 50, 55, 57)
    tune = (78, 76, 74, 73, 71, 69, 71, 73, 74, 73, 71, 69, 67, 66, 67, 69)
    step = .375 if index == 0 else .22 + (index % 6) * .027
    size = (3, 1, 3, 4, 2, 3, 4, 5, 3, 4, 3, 7, 3)[index % 13]
    for beat in range(int((seconds - .4) / step)):
        at = .12 + beat * step + (0 if index < 12 else .09 * np.sin(beat / 4))
        source = tune[beat % len(tune)] if index == 0 else 62 + (beat * 5 + beat // 5 + index) % 13
        bass = canon[(beat // 2) % len(canon)] - 12 if index == 0 else 38 + (beat * 3 + index) % 13
        parts = [(source, "melody"), (bass, "bass"), (bass + 19, "harmony"),
                 (source - 9, "countermelody"), (bass + 24, "harmony"),
                 (bass + 16, "harmony"), (source + 12, "harmony")]
        for i, (pitch, role) in enumerate(parts[:size]):
            if i == 1 and beat % 2:
                continue
            if index == 1 and beat % 5 == 0:
                continue
            begin = at + (rng.uniform(-.018, .018) if index >= 13 else 0)
            length = step * (1.8 if i == 1 else (.35 if index % 8 == 5 else .92))
            if index == 12 and i == 1:
                length = 1.4
                if beat % 8:
                    continue
            end = min(seconds - .02, begin + length)
            t = np.arange(int((end - begin) * rate)) / rate
            phase = t * midi_hz(pitch) * 2 * np.pi
            phase += .065 * np.sin(2 * np.pi * 5.3 * t) if index in (4, 5, 6, 10, 18) else 0
            amp = .18 / (1 + .25 * i)
            if index in (1, 2, 3, 8, 9):
                amp *= np.exp(-t * 4)
            signal = amp * (np.sin(phase) + .28 * np.sin(phase * 2) + .09 * np.sin(phase * 3))
            signal *= np.minimum(1, np.minimum(t, end - begin - t) / .014)
            start = round(begin * rate)
            mix[start:start + len(signal)] += signal
            notes.append(Estimate(begin, end, pitch, .75, 1, role))
        if index in (9, 10, 11, 19):
            start = round(at * rate)
            mix[start:start + 700] += .05 * rng.normal(size=700) * np.exp(-np.arange(700) / 140)
    if index in (15, 16, 20):
        delay = round(rate * .083)
        mix[delay:] += .26 * mix[:-delay].copy()
    if index in (17, 18, 20):
        mix *= np.linspace(.15, 1.1, len(mix), dtype=np.float32)
    mix /= max(1, float(np.max(abs(mix))) / .88)
    sf.write(directory / "mix.flac", mix, rate, subtype="PCM_24")
    save_midi(directory / "reference.mid", notes)
    return directory / "mix.flac", tuple(sorted(notes, key=lambda n: (n.start, n.note)))


def motor_metrics(reference, result):
    source = tuple(Estimate(t.start_us / 1e6, t.end_us / 1e6, t.source.number, 1, 1) for t in result.tones)
    result_metrics = compare(reference, source)
    harmony = tuple(n for n in reference if n.voice == "harmony")
    result_metrics["chord_recall"] = compare(harmony, source)["recall"] if harmony else None
    result_metrics.update(asdict(result.counts))
    result_metrics["adoption"] = len(source) / max(1, result.counts.original)
    role_last = {}
    changes = 0
    for tone in result.tones:
        role = tone.source.track
        if role in role_last and role_last[role] != tone.motor:
            changes += 1
        role_last[role] = tone.motor
    result_metrics["track_lane_changes"] = changes
    active = set()
    for n in source:
        active.update(range(round(n.start * 50), round(n.end * 50)))
    target = set()
    for n in reference:
        target.update(range(round(n.start * 50), round(n.end * 50)))
    gaps = sorted(target - active)
    result_metrics["missing_sound_ms"] = len(gaps) * 20
    result_metrics["missing_sound_runs"] = sum(i == 0 or t > gaps[i - 1] + 1 for i, t in enumerate(gaps))
    return result_metrics


def timed(callback):
    cpu, wall = process_time(), perf_counter()
    value = callback()
    elapsed = perf_counter() - wall
    return value, {"wall_s": elapsed, "cpu_pct_single_core": 100 * (process_time() - cpu) / max(.001, elapsed),
                   "process_peak_rss_mib": memory()[1]}


def run(root, target, only_long=False, skip_long=False):
    target.mkdir(parents=True, exist_ok=True)
    cache = target / "cache"
    profiles = tuple(replace(p, enabled=p.id < 4) for p in default_profiles())
    if not only_long:
        previous = json.loads((root.parent / "phase4d-evaluation.json").read_text(encoding="utf-8"))
        rows = {}
        for item in json.loads((root / "manifest.json").read_text(encoding="utf-8")):
            name = item["case"]
            if item["split"] != "held-out":
                continue
            source = root / name / "mix.wav"
            song, ref = reference_midi(root / name / "reference.mid")
            high, elapsed = timed(lambda: analyze(source, cache, "HIGH"))
            studio, studio_elapsed = timed(lambda: analyze(source, cache, "STUDIO"))
            fusion, _ = timed(lambda: analyze(source, cache, "STUDIO", compare_fusion=True))
            baseline = previous[name]
            rows[name] = {mode: baseline[mode]["transcription"] for mode in ("POLY", "STANDARD", "MUSIC", "QUALITY")}
            rows[name].update(HIGH=compare(ref, high.corrected), STUDIO=compare(ref, studio.corrected),
                              FFT_fusion=compare(ref, fusion.corrected), HIGH_time=elapsed, STUDIO_time=studio_elapsed)
            _, old = reference_midi(root / name / "QUALITY.mid")
            rows[name]["motor"] = {
                "reference_old": motor_metrics(ref, arrange(song, profiles)),
                "reference_new": motor_metrics(ref, arrange_studio(ref, high.duration, studio_profiles(profiles, 3))),
                "old_old": baseline["QUALITY"]["motors"],
                "old_new": motor_metrics(ref, arrange_studio(old, high.duration, studio_profiles(profiles, 3))),
                "new_old": motor_metrics(ref, motor_arrangement(high.corrected, high.duration, profiles, "QUALITY")[1]),
                "new_new": motor_metrics(ref, arrange_studio(high.corrected, high.duration, studio_profiles(profiles, 3))),
            }
            print(name, rows[name]["HIGH"]["f1"], rows[name]["STUDIO"]["f1"], flush=True)
        (target / "heldout.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
        engine = BasicPitch()
        additional = {}
        for index in range(21):
            directory = target / ("canon" if index == 0 else f"fixture-{index:02}")
            path, ref = fixture(directory, index)
            high, elapsed = timed(lambda: analyze(path, cache, "HIGH"))
            fft, fft_elapsed = timed(lambda: analyze(path, cache, "STANDARD", "FFT POLY"))
            separated, hpss_elapsed = timed(lambda: engine.transcribe(harmonic(open_audio(path)), "QUALITY").notes)
            additional[directory.name] = dict(split="development" if index in (1, 2, 7, 12, 17) else "new-evaluation",
                basic=compare(ref, high.original), fft=compare(ref, fft.corrected), high=compare(ref, high.corrected),
                hpss=compare(ref, separated), high_time=elapsed, fft_time=fft_elapsed, hpss_time=hpss_elapsed)
            if index == 0:
                # Reference-assist uses a distinct tempo and ornament realization, separate from unassisted metrics.
                related = tuple(replace(n, start=n.start * 1.06 + .013, end=n.end * 1.06 + .017)
                                for i, n in enumerate(ref) if i % 12 != 0)
                assisted, report = assist(high.corrected, related)
                additional[directory.name]["reference_assisted"] = compare(ref, assisted)
                additional[directory.name]["reference_report"] = asdict(report)
                for count in COUNTS:
                    additional[directory.name][f"{count}MG"] = motor_metrics(ref, arrange_studio(
                        high.corrected, high.duration, studio_profiles(profiles, count)))
                export(directory, high, path, {"mode": "HIGH"}, profiles, COUNTS, "AUTO",
                       structure(high.corrected, high.duration))
            print(directory.name, additional[directory.name]["high"]["f1"], flush=True)
        (target / "additional.json").write_text(json.dumps(additional, indent=2), encoding="utf-8")
    if skip_long:
        return
    durations = {}
    for seconds in (60, 180, 300):
        path, _ = fixture(target / f"{seconds}s", 8, seconds)
        high, elapsed = timed(lambda: analyze(path, cache, "HIGH"))
        arranged, arranging = timed(lambda: arrange_studio(high.corrected, high.duration, studio_profiles(profiles, 3)))
        durations[seconds] = dict(analysis=elapsed, arrangement=arranging, notes=len(high.corrected),
                                  adopted=arranged.counts.adopted)
        print(seconds, durations[seconds], flush=True)
        (target / "duration.json").write_text(json.dumps(durations, indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("corpus", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("--only-long", action="store_true")
    parser.add_argument("--skip-long", action="store_true")
    args = parser.parse_args()
    run(args.corpus, args.target, args.only_long, args.skip_long)

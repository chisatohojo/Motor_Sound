"""Generate an original, deterministic evaluation corpus with FluidSynth."""

import argparse
import json
import subprocess
from pathlib import Path

import mido
import numpy as np
import soundfile as sf

CASES = {
    "piano_line": (("tune", 0),), "piano_chords": (("tune", 0), ("chords", 0), ("bass", 0)),
    "violin": (("tune", 40),), "cello": (("tune", 42),),
    "duet": (("tune", 40), ("bass", 42)), "trio": (("tune", 40), ("counter", 41), ("bass", 42)),
    "quartet": (("tune", 40), ("counter", 40), ("chords", 41), ("bass", 42)),
    "piano_strings": (("tune", 0), ("counter", 48), ("bass", 42)), "guitar": (("tune", 24), ("chords", 25)),
    "bass_song": (("tune", 4), ("counter", 26), ("bass", 33)),
    "rock_pop": (("tune", 53), ("chords", 29), ("bass", 34), ("drums", 0)),
    "game": (("tune", 80), ("counter", 81), ("bass", 38), ("drums", 0)),
    "electronic": (("tune", 81), ("chords", 89), ("bass", 39), ("drums", 0)),
    "orchestra": (("tune", 73), ("counter", 60), ("chords", 48), ("bass", 43), ("drums", 0)),
    "voice_like": (("tune", 54), ("chords", 0), ("bass", 32)),
    "fast": (("tune", 0),), "sustain": (("tune", 52),), "repeated": (("tune", 10),),
    "vibrato": (("tune", 40),), "reverb": (("tune", 24), ("counter", 48), ("bass", 43)),
    "imbalance": (("tune", 65), ("chords", 4), ("bass", 33)), "silence": (("tune", 0), ("bass", 42)),
}
CALIBRATION = {"piano_line", "duet", "fast", "reverb", "game"}
RATE = 44100


def part(role, case, variant):
    scale = (0, 2, 3, 5, 7, 9, 10) if variant % 2 else (0, 2, 4, 5, 7, 9, 11)
    root = 60 + (variant * 5 % 9) - 4
    t = 0.24
    theme = [0, 2, 4, 2, 3, 5, 4, 1, 3, 2, 1, 0] if variant % 3 else [4, 3, 1, 2, 4, 6, 5, 4, 1, 3, 2, 0]
    length = 5.8
    notes = []
    if role == "tune":
        if case == "sustain":
            return [(.3, 2.8, root + 4, 85), (3.05, 5.55, root + 7, 82)]
        speed = .145 if case in ("fast", "repeated") else .40
        for i in range(round((length - t) / speed)):
            degree = 2 if case == "repeated" and i < 12 else theme[i % len(theme)]
            duration = speed * (.71 if i % 4 == 2 else .92)
            if case != "silence" or not 2.05 < t < 3.5:
                notes.append((t, t + duration, root + scale[degree], 78 + 4 * (i % 3)))
            t += speed * (1.2 if i % 5 == 3 and case != "repeated" else 1)
    elif role in ("bass", "chords"):
        for i, degree in enumerate((0, 3, 5, 4, 0, 4)):
            t = .12 + i * .92
            if case == "silence" and 1.8 < t < 3.5:
                continue
            if role == "bass":
                notes.extend(((t, t + .58, root + scale[degree] - 24, 76),
                              (t + .62, t + .87, root + scale[(degree + 4) % 7] - 24, 71)))
            else:
                for j in (0, 2, 4):
                    index = degree + j
                    pitch = root + scale[index % 7] + 12 * (index // 7) - 12
                    notes.append((t + j * .021, t + .62 - j * .018, pitch, 63 + j))
    elif role == "counter":
        for i in range(10):
            t = .51 + .53 * i
            notes.append((t, t + (.45 if i % 3 else .28), root + scale[theme[(i + 5) % 12]] - 7, 73))
    else:
        for i in range(24):
            t = .08 + .24 * i
            notes.append((t, t + .08, (36, 42, 38, 42)[i % 4], 70))
    return notes


def write_midi(path, parts, vibrato=False):
    midi = mido.MidiFile(ticks_per_beat=1000)
    tempo = midi.add_track("Tempo")
    tempo.append(mido.MetaMessage("set_tempo", tempo=1000000))
    for channel, (role, program, notes) in enumerate(parts):
        if role == "drums":
            channel = 9
        track = midi.add_track(role)
        track.append(mido.Message("program_change", channel=channel, program=program))
        events = []
        for start, end, pitch, velocity in notes:
            events.extend(((round(start * 1000), 2, pitch, velocity), (round(end * 1000), 0, pitch, 0)))
            if vibrato:
                events.extend((ms, 1, round(460 * np.sin(ms * .037)), 0)
                              for ms in range(round(start * 1000), round(end * 1000), 18))
                events.append((round(end * 1000), 1, 0, 0))
        last = 0
        for sample, kind, key, value in sorted(events):
            if kind == 1:
                msg = mido.Message("pitchwheel", channel=channel, pitch=key, time=sample - last)
            else:
                msg = mido.Message("note_on" if kind else "note_off", channel=channel,
                                   note=key, velocity=value, time=sample - last)
            track.append(msg)
            last = sample
    midi.save(path)


def corpus(output, renderer, soundfont):
    output.mkdir(parents=True, exist_ok=True)
    entries = []
    for i, (name, voices) in enumerate(CASES.items()):
        directory = output / name
        directory.mkdir(exist_ok=True)
        song = [(role, program, part(role, name, i + 7)) for role, program in voices]
        write_midi(directory / "reference.mid", song, name == "vibrato")
        stems = []
        for role, program, notes in song:
            midi = directory / f"{role}.mid"
            wav = midi.with_suffix(".wav")
            write_midi(midi, ((role, program, notes),), name == "vibrato")
            subprocess.run([str(renderer), "-ni", "-R", "1" if name == "reverb" else "0", "-C", "0",
                            "-r", str(RATE), "-F", str(wav), str(soundfont), str(midi)],
                           check=True, stdout=subprocess.DEVNULL)
            data, _ = sf.read(wav, dtype="float32", always_2d=True)
            stems.append(data * (.22 if name == "imbalance" and role == "tune" else 1))
        mix = np.zeros((max(len(stem) for stem in stems), 2), np.float32)
        for stem in stems:
            mix[:len(stem)] += stem
        divisor = max(float(np.max(np.abs(mix))), .01)
        sf.write(directory / "mix.wav", mix * (.72 / divisor), RATE)
        entries.append({"case": name, "split": "development" if name in CALIBRATION else "held-out",
                        "parts": [role for role, _ in voices]})
    (output / "manifest.json").write_text(json.dumps(entries, indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("fluidsynth", type=Path)
    parser.add_argument("soundfont", type=Path)
    args = parser.parse_args()
    corpus(args.output, args.fluidsynth, args.soundfont)

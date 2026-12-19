"""Portable Studio project, standard MIDI and validated exact motor events."""

import csv
import json
from dataclasses import asdict
from hashlib import sha256
from io import BytesIO, StringIO
from math import isfinite
from pathlib import Path

import mido

from .arrangement import Arrangement, Counts, Tone
from .library import atomic_write
from .midi import Note, STUDIO_MARKER
from .profiles import MAX_NOTE_MS
from .studio_analysis import Analysis
from .studio_arrange import COUNTS, arrange_studio, studio_profiles
from .transcription import Estimate, midi_bytes

SCHEMA = 1
CHANNELS = (0, 1, 2, 3, 4, 5, 6, 7, 8, 10)


def _json(path, data):
    atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8"))


def _csv(path, keys, rows):
    out = StringIO(newline="")
    writer = csv.DictWriter(out, keys)
    writer.writeheader()
    writer.writerows(rows)
    atomic_write(path, out.getvalue().encode("utf-8-sig"))


def sidecar(path):
    return path.with_suffix(".motor.json")


def save_motor(path, arrangement, count, duration):
    if count not in COUNTS:
        raise ValueError("対象モーター台数が無効です")
    midi = mido.MidiFile(type=1, ticks_per_beat=1000)
    conductor = midi.add_track(f"Motor_Sound Studio {count}MG")
    conductor.append(mido.MetaMessage("set_tempo", tempo=1000000))
    conductor.append(mido.MetaMessage("marker", text=STUDIO_MARKER))
    conductor.append(mido.MetaMessage("end_of_track", time=round(duration * 1000)))
    rows = []
    for lane, channel in enumerate(CHANNELS[:count], 1):
        track = midi.add_track(f"M{lane}")
        at = 0
        for tone in (t for t in arrangement.tones if t.motor == lane):
            start, end = round(tone.start_us / 1000), round(tone.end_us / 1000)
            track.append(mido.Message("note_on", channel=channel, note=tone.note, velocity=tone.source.velocity,
                                      time=start - at))
            track.append(mido.Message("note_off", channel=channel, note=tone.note, velocity=0, time=end - start))
            at = end
            rows.append(dict(lane=lane, start_us=tone.start_us, end_us=tone.end_us,
                             source_note=tone.source.number, note=tone.note, millihz=round(tone.hz * 1000),
                             velocity=tone.source.velocity, min_ms=tone.min_ms, max_ms=tone.max_ms))
    output = BytesIO()
    midi.save(file=output)
    data = output.getvalue()
    rows.sort(key=lambda row: (row["start_us"], row["lane"]))
    _json(sidecar(path), {"schema": SCHEMA, "midi_sha256": sha256(data).hexdigest(), "count": count,
                         "events": rows})
    atomic_write(path, data)
    _csv(path.with_suffix(".csv"), ("lane", "start_us", "end_us", "source_note", "note", "millihz",
                                   "velocity", "min_ms", "max_ms"), rows)


def load_motor(path, song, profiles):
    """Return exact tones or refuse; never fall back to AUTO for a marked score."""
    try:
        path = Path(path)
        data = json.loads(sidecar(path).read_text(encoding="utf-8"))
        if not song.studio or data["schema"] != SCHEMA or data["midi_sha256"] != sha256(path.read_bytes()).hexdigest():
            raise ValueError("MIDI と関連 JSON が一致しません")
        count = data["count"]
        if type(count) is not int or count not in COUNTS:
            raise ValueError("台数が無効です")
        motors = {p.id: p for p in profiles if p.enabled}
        if count > 4 or not set(range(1, count + 1)) <= motors.keys():
            raise ValueError("現在の有効モーターではこの台数の編曲を演奏できません")
        tones, end_by_motor = [], {}
        notes = {(n.track - 1, n.start_us, n.end_us, n.number, n.velocity): n for n in song.notes}
        for row in data["events"]:
            values = [row[key] for key in ("lane", "start_us", "end_us", "source_note", "note",
                                          "millihz", "velocity", "min_ms", "max_ms")]
            if any(type(value) is not int for value in values):
                raise ValueError("イベントの型が無効です")
            lane, start, end, original, note, millihz, vel, min_ms, max_ms = values
            start_ms, end_ms = round(start / 1000), round(end / 1000)
            midi_note = notes.pop((lane, start_ms * 1000, end_ms * 1000, note, vel), None)
            if not (1 <= lane <= count and 0 <= start < end <= song.duration_us + 500 and 0 <= original <= 127
                    and start >= end_by_motor.get(lane, 0) and 1 <= min_ms <= max_ms <= MAX_NOTE_MS
                    and min_ms * 1000 <= end - start <= max_ms * 1000 and midi_note is not None
                    and midi_note.channel == CHANNELS[lane - 1] + 1):
                raise ValueError("イベントが MIDI の内容または安全範囲と一致しません")
            p = motors[lane]
            allowed = p.playable(note)
            if (allowed is None or round(allowed * 1000) != millihz or end - start > p.max_ms * 1000
                    or end - start < p.min_ms * 1000):
                raise ValueError(f"M{lane} のプロファイルと編曲時の周波数・発音長が一致しません")
            end_by_motor[lane] = end
            source = Note(midi_note.id, start, end, original, vel, midi_note.track, midi_note.channel, 0)
            tones.append(Tone(start, end, source, note, millihz / 1000, lane,
                              max(min_ms, p.min_ms), min(max_ms, p.max_ms)))
        if notes or not tones:
            raise ValueError("MIDI とイベント数が一致しません")
    except (OSError, TypeError, KeyError, ValueError, OverflowError) as exc:
        raise ValueError(f"専用 MIDI を再生できません。編曲をやり直すか、関連 JSON を確認してください。{exc}") from exc
    folded = sum(t.note != t.source.number for t in tones)
    outcomes = {t.source.id: "folded" if t.note != t.source.number else "adopted" for t in tones}
    return Arrangement(tuple(sorted(tones, key=lambda t: (t.start_us, t.motor))),
                       Counts(len(tones), len(tones), folded, 0, 0, 0, 0), outcomes)


def write_project(path, analysis, source, settings):
    _json(path, {"schema": SCHEMA, "source": str(Path(source).resolve()), "settings": settings,
                 "analysis": asdict(analysis)})


def read_project(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    items = data["analysis"]
    if data["schema"] != SCHEMA or not isinstance(data["settings"], dict):
        raise ValueError("対応していないプロジェクト形式です")
    duration = float(items["duration"])
    if not isfinite(duration) or duration <= 0:
        raise ValueError("プロジェクトの時間が無効です")
    parts = []
    for key in ("original", "corrected"):
        notes = tuple(Estimate(**n) for n in items[key])
        if any(not (0 <= n.start < n.end <= duration or 0 <= n.start < duration < n.end < duration + .01)
               or type(n.note) is not int or not 0 <= n.note <= 127
               or not isfinite(n.confidence) or not isfinite(n.strength)
               or n.voice not in ("", "melody", "bass", "harmony", "countermelody") for n in notes):
            raise ValueError("プロジェクトに不正な音符が含まれています")
        parts.append(tuple(sorted(notes, key=lambda n: (n.start, n.note))))
    return Path(data["source"]), data["settings"], Analysis(*parts, duration, items["provider"],
                                                            tuple(items["waveform"]))


def export(directory, analysis, source, settings, profiles, counts, style, structure, reference=None,
           *, cancel=lambda: False):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    write_project(directory / "project.json", analysis, source, settings)
    for name, notes in (("original", analysis.original), ("corrected", analysis.corrected)):
        atomic_write(directory / f"{name}.mid", midi_bytes(notes))
    fields = ("stage", "start", "end", "note", "strength", "confidence", "voice", "evidence")
    adjusted = {analysis.corrected[i] for i in getattr(reference, "adjusted", ()) if i < len(analysis.corrected)}
    _csv(directory / "notes.csv", fields,
         (dict(stage=stage, evidence="reference-assisted" if stage == "corrected" and n in adjusted else "detected",
               **asdict(n)) for stage, notes in (("original", analysis.original), ("corrected", analysis.corrected))
          for n in notes))
    summaries = {}
    for count in counts:
        if cancel():
            raise InterruptedError
        result = arrange_studio(analysis.corrected, analysis.duration, studio_profiles(profiles, count), style,
                                cancel=cancel)
        save_motor(directory / f"motor_{count}mg.mid", result, count, analysis.duration)
        summaries[count] = asdict(result.counts)
    _json(directory / "analysis.json", {"schema": SCHEMA, "provider": analysis.provider, "duration": analysis.duration,
                                       "style": style, "structure": asdict(structure), "arrangements": summaries,
                                       "reference": asdict(reference) if reference else None})

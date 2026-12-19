from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from struct import error as StructError

import mido

STUDIO_MARKER = "Motor_Sound Studio v1"

@dataclass(frozen=True)
class Note:
    id: int
    start_us: int
    end_us: int
    number: int
    velocity: int
    track: int
    channel: int
    program: int

    @property
    def percussion(self) -> bool:
        return self.channel == 10


@dataclass(frozen=True)
class Tempo:
    start_us: int
    us_per_beat: int


@dataclass(frozen=True)
class Program:
    start_us: int
    track: int
    channel: int
    number: int


@dataclass(frozen=True)
class Song:
    name: str
    format: int
    duration_us: int
    tracks: tuple[str, ...]
    channels: tuple[int, ...]
    notes: tuple[Note, ...]
    tempos: tuple[Tempo, ...]
    programs: tuple[Program, ...]
    unpaired: int
    studio: bool = False


def read_midi(path: Path) -> Song:
    try:
        midi = mido.MidiFile(path)
    except (OSError, EOFError, TypeError, ValueError, IndexError, KeyError, StructError) as exc:
        raise ValueError(f"MIDI ファイルを読み込めません ({path.name})。") from exc
    if midi.type not in (0, 1):
        raise ValueError("SMF Type 0 / 1 に対応しています。Type 2 は使用できません。")
    if midi.ticks_per_beat <= 0:
        raise ValueError("SMPTE 時間形式には対応していません。")
    if midi.type == 0 and len(midi.tracks) != 1:
        raise ValueError("SMF Type 0 にはトラックが1つ必要です。")

    names, messages, channels = [], [], set()
    studio = False
    end_tick = 0
    for track_no, track in enumerate(midi.tracks, 1):
        names.append(track.name or f"Track {track_no}")
        tick = 0
        for order, message in enumerate(track):
            tick += message.time
            if message.type == "marker" and message.text == STUDIO_MARKER:
                studio = True
            if hasattr(message, "channel"):
                channels.add(message.channel + 1)
            if message.type in ("set_tempo", "note_on", "note_off", "program_change"):
                messages.append((tick, track_no, order, message))
        end_tick = max(end_tick, tick)

    tempos = [Tempo(0, 500000)]
    programs, notes = [], []
    programs_by_channel = [0] * 16
    active = defaultdict(list)
    beat_time, previous_tick, weighted_time, uid, unpaired = 500000, 0, 0, 0, 0
    for tick, track, _, msg in sorted(messages):
        # Accumulate the exact numerator before rounding absolute timestamps.
        weighted_time += (tick - previous_tick) * beat_time
        previous_tick = tick
        now = weighted_time // midi.ticks_per_beat
        if msg.type == "set_tempo":
            if msg.tempo <= 0:
                raise ValueError("テンポが 0 の MIDI ファイルは再生できません。")
            beat_time = msg.tempo
            point = Tempo(now, beat_time)
            if tempos[-1].start_us == now:
                tempos[-1] = point
            else:
                tempos.append(point)
        elif msg.type == "program_change":
            programs_by_channel[msg.channel] = msg.program
            programs.append(Program(now, track, msg.channel + 1, msg.program))
        else:
            key = (msg.channel, msg.note)
            if msg.type == "note_on" and msg.velocity:
                uid += 1
                active[key].append((uid, now, track, msg.velocity, programs_by_channel[msg.channel]))
            elif active.get(key):
                # Prefer a matching track for layered voices, preserving FIFO within it.
                matches = active[key]
                index = next((i for i, entry in enumerate(matches) if entry[2] == track), 0)
                note_id, start, source_track, velocity, program = matches.pop(index)
                if start < now:
                    notes.append(Note(note_id, start, now, msg.note, velocity, source_track,
                                      msg.channel + 1, program))
                else:
                    unpaired += 1
                if not matches:
                    del active[key]
            else:
                unpaired += 1

    duration = (weighted_time + (end_tick - previous_tick) * beat_time) // midi.ticks_per_beat
    if not notes:
        raise ValueError("再生できる長さを持つ音符が MIDI ファイルにありません。")
    return Song(path.name, midi.type, duration, tuple(names), tuple(sorted(channels)),
                tuple(sorted(notes, key=lambda note: (note.start_us, note.id))),
                tuple(tempos), tuple(programs), unpaired + sum(map(len, active.values())), studio)

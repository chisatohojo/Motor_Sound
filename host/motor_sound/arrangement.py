from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from itertools import groupby

from .midi import Note, Song
from .profiles import MotorProfile, fold, source_shift

MODES = ("AUTO", "TRACK", "HIGH / LOW", "SOLO")


@dataclass(frozen=True)
class Route:
    motor: int
    track: int | None = None
    channel: int | None = None

    def accepts(self, note: Note) -> bool:
        return ((self.track is None or self.track == note.track)
                and (self.channel is None or self.channel == note.channel))


@dataclass(frozen=True)
class Assignment:
    mode: str = "AUTO"
    routes: tuple[Route, ...] = ()
    solo: int = 1
    muted: frozenset[int] = frozenset()


@dataclass(frozen=True)
class Tone:
    start_us: int
    end_us: int
    source: Note
    note: int
    hz: float
    motor: int
    min_ms: int
    max_ms: int


@dataclass(frozen=True)
class Counts:
    original: int
    adopted: int
    folded: int
    polyphony: int
    out_of_range: int
    filtered: int
    percussion: int


@dataclass(frozen=True)
class Arrangement:
    tones: tuple[Tone, ...]
    counts: Counts


def arrange(song: Song, profiles: tuple[MotorProfile, ...], options: Assignment = Assignment()) -> Arrangement:
    if options.mode not in MODES:
        raise ValueError("割り当てモードが不正です。")
    high_motor = min((profile.id for profile in profiles), default=1)
    profiles = tuple(sorted((profile for profile in profiles if profile.enabled
                             and profile.id not in options.muted
                             and (options.mode != "SOLO" or profile.id == options.solo)),
                            key=lambda profile: profile.id))
    route = {entry.motor: entry for entry in options.routes}
    voices = defaultdict(Counter)
    for note in song.notes:
        if not note.percussion:
            voices[note.track, note.channel][note.number] += 1
    voice_count = {key: sum(counts.values()) for key, counts in voices.items()}
    voice_pitch = {key: sum(note * count for note, count in counts.items()) / voice_count[key]
                   for key, counts in voices.items()}
    pitch_extremes = (min(voice_pitch.values(), default=0), max(voice_pitch.values(), default=0))
    shifts = {(profile.id, key): source_shift(profile, counts)
              for profile in profiles for key, counts in voices.items()}

    choices = {}
    eligible, filtered, out_of_range = [], 0, 0
    percussion = sum(note.percussion for note in song.notes)
    for note in song.notes:
        if note.percussion:
            continue
        possible = [profile for profile in profiles if options.mode != "TRACK"
                    or route.get(profile.id, Route(profile.id)).accepts(note)]
        if not possible:
            filtered += 1
            continue
        key = (note.track, note.channel)
        for profile in possible:
            target = fold(profile, note.number, shifts[profile.id, key])
            if target is not None:
                choices[profile.id, note.id] = target
        if any((profile.id, note.id) in choices for profile in possible):
            eligible.append(note)
        else:
            out_of_range += 1

    edges = sorted((t, start, note.id, note) for note in eligible
                   for t, start in ((note.start_us, True), (note.end_us, False)))
    active, playing, lanes = {}, {}, defaultdict(list)
    by_id = {profile.id: profile for profile in profiles}
    adopted, folded = set(), set()
    position = 0
    for boundary, group in groupby(edges, key=lambda edge: edge[0]):
        for motor, note in playing.items():
            profile = by_id[motor]
            transposed, hz = choices[motor, note.id]
            tone = Tone(position, boundary, note, transposed, hz, motor, profile.min_ms, profile.max_ms)
            lane = lanes[motor]
            if lane and lane[-1].end_us == position and lane[-1].source.id == note.id:
                lane[-1] = replace(lane[-1], end_us=boundary)
            else:
                lane.append(tone)
            adopted.add(note.id)
            if transposed != note.number:
                folded.add(note.id)
        for _, on, uid, note in group:
            if on:
                active[uid] = note
            else:
                active.pop(uid, None)
        position = boundary
        if options.mode == "HIGH / LOW":
            playing = {}
        else:
            playing = {motor: note for motor, note in playing.items() if note.id in active}
        taken = {note.id for note in playing.values()}

        def choose(profile, preferred_only):
            melody = (profile.role != "accompaniment" and profile.id == profiles[0].id
                      or profile.role == "melody")
            sign = -1 if melody else 1
            if options.mode == "HIGH / LOW":
                sign = -1 if profile.id == high_motor else 1
            candidates = [note for note in active.values()
                          if note.id not in taken and (profile.id, note.id) in choices
                          and (options.mode == "TRACK" or all(
                              (note.track, note.channel, note.number)
                              != (used.track, used.channel, used.number) for used in playing.values()))]
            if preferred_only and len(voices) > 1:
                pitch = pitch_extremes[melody]
                candidates = [note for note in candidates if voice_pitch[note.track, note.channel] == pitch]

            def rank(note):
                key = note.track, note.channel
                if options.mode == "AUTO":
                    return (sign * voice_pitch[key], -voice_count[key], sign * note.number,
                            -note.velocity, note.id)
                return (sign * note.number, -note.velocity, note.id)

            if candidates:
                selected = min(candidates, key=rank)
                playing[profile.id] = selected
                taken.add(selected.id)

        passes = (True, False) if options.mode == "AUTO" else (False,)
        for preferred_only in passes:
            for profile in profiles:
                if profile.id not in playing:
                    choose(profile, preferred_only)

    notes = tuple(sorted((tone for lane in lanes.values() for tone in lane),
                         key=lambda tone: (tone.start_us, tone.motor)))
    counts = Counts(len(song.notes), len(adopted), len(folded), len(eligible) - len(adopted),
                    out_of_range, filtered, percussion)
    return Arrangement(notes, counts)

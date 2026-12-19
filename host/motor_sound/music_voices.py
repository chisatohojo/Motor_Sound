"""Track virtual musical parts and feed the existing MIDI arrangement engine."""

from dataclasses import replace
from statistics import median

from .arrangement import Assignment, Route, arrange
from .midi import Note, Song, Tempo
from .transcription import VOICE_LABELS


def _path(notes, bass, context):
    if not notes:
        return set()
    center = median(n.note for n in notes)
    prior = ([], [])
    by_end = iter(sorted(range(len(notes)), key=lambda j: notes[j].end))
    next_earlier = next(by_end, None)
    best_earlier = None
    for i, note in enumerate(notes):
        duration = min(.65, note.end - note.start)
        register = max(-12, min(12, (center - note.note) if bass else (note.note - center)))
        rhythmic = sum(abs(other.start - note.start) < .036 and other.note != note.note
                       for other in notes[max(0, i - 6):i + 7])
        value = .48 + duration + .5 * note.confidence + register * (.075 if bass else .025)
        value += min(rhythmic, 3) * (.06 if bass else -.05)
        scores, links = prior
        while next_earlier is not None and notes[next_earlier].end < note.start - context:
            j = next_earlier
            if best_earlier is None or (scores[j], -j) > (scores[best_earlier], -best_earlier):
                best_earlier = j
            next_earlier = next(by_end, None)
        best = (0.0, None)
        for j in range(i - 1, -1, -1):
            last = notes[j]
            if note.start - last.start > context:
                break
            gap = note.start - last.end
            if gap < -.045 or note.start - last.start < .052:
                continue
            leap = abs(note.note - last.note)
            penalty = .025 * leap + .033 * max(0, leap - (10 if bass else 7)) + .28 * max(0, gap)
            if scores[j] - penalty > best[0]:
                best = scores[j] - penalty, j
        # Restart after long rests without losing segments that have already been tracked.
        if best[1] is None and best_earlier is not None:
            best = scores[best_earlier] * .98, best_earlier
        scores.append(value + best[0])
        links.append(best[1])
    index = max(range(len(notes)), key=prior[0].__getitem__)
    selected = set()
    while index is not None:
        selected.add(notes[index])
        index = prior[1][index]
    return selected


def voices(notes, mode="MUSIC"):
    if not notes or mode in ("FAST", "STANDARD"):
        return notes
    context = 2.4 if mode == "QUALITY" else 1.2
    melody = _path(notes, False, context)
    remainder = tuple(n for n in notes if n not in melody)
    bass = _path(remainder, True, context)
    remaining = tuple(n for n in remainder if n not in bass)
    counter = _path(remaining, False, context)
    tags = ((melody, "melody"), (bass, "bass"), (counter, "countermelody"))
    return tuple(replace(n, voice=next((name for path, name in tags if n in path), "harmony")) for n in notes)


def as_song(notes, duration):
    events = tuple(Note(i, round(n.start * 1e6), round(n.end * 1e6), n.note,
                        max(1, min(127, round(n.strength * 127))),
                        VOICE_LABELS.index(n.voice) + 1 if n.voice else 1,
                        VOICE_LABELS.index(n.voice) + 1 if n.voice else 1, 0)
                   for i, n in enumerate(notes, 1))
    return Song("AI", 1, round(duration * 1e6), VOICE_LABELS, tuple(range(1, 5)), events,
                (Tempo(0, 500000),), (), 0)


def motor_arrangement(notes, duration, profiles, mode):
    tagged = voices(notes, mode)
    song = as_song(tagged, duration)
    enabled = tuple(p for p in profiles if p.enabled)
    if not tagged or not tagged[0].voice or len(enabled) < 2:
        return tagged, arrange(song, enabled, Assignment(priority=(1, 3, 4, 2)))
    mapping = ("melody", "bass", "harmony", "countermelody")
    existing = {p.id: p.role for p in enabled}
    remaining = list(enabled)
    chosen = []
    for voice in mapping[:len(enabled)]:
        selected = max(remaining, key=lambda p: (existing[p.id] == voice,
                       sum(p.playable(n.note + shift) is not None for n in tagged if n.voice == voice
                           for shift in (-24, -12, 0, 12)), -p.id))
        remaining.remove(selected)
        chosen.append(Route(selected.id, VOICE_LABELS.index(voice) + 1))
    if len(chosen) == 3:
        # Route the counterline and chord colour through the same accompaniment lane.
        tagged = tuple(replace(n, voice="harmony") if n.voice == "countermelody" else n for n in tagged)
        song = as_song(tagged, duration)
    return tagged, arrange(song, enabled, Assignment(mode="TRACK", routes=tuple(chosen), priority=(1, 3, 4, 2)))

"""Phrase-bounded beam search for a fixed set of monophonic motor lanes."""

from collections import Counter
from dataclasses import replace
from functools import lru_cache
from itertools import groupby
from statistics import median

from .arrangement import Arrangement, Counts, Tone
from .music_voices import as_song
from .profiles import MotorProfile, fold

COUNTS = (1, 2, 3, 4, 6, 8, 10)
STYLES = ("AUTO", "MELODY", "BALANCED", "HARMONY", "PIANO", "ENSEMBLE", "RHYTHM")
ROLES = ("melody", "bass", "countermelody", "harmony")
# Melody, bass, counterline, harmony, continuity, rhythmic accent.
WEIGHTS = {
    "MELODY": (4.7, 1.10, 1.35, .90, .65, .20),
    "BALANCED": (3.35, 2.40, 1.55, 1.15, .65, .35),
    "HARMONY": (2.25, 1.85, 2.25, 2.20, .30, .25),
    "PIANO": (3.45, 2.85, 1.40, 1.00, .75, .50),
    "ENSEMBLE": (2.75, 2.00, 2.05, 1.25, 1.20, .25),
    "RHYTHM": (2.45, 2.30, 1.15, 1.10, .30, 1.60),
}


def studio_profiles(profiles, count):
    if count not in COUNTS:
        raise ValueError("対象モーター台数が無効です")
    real = {p.id: p for p in profiles}
    return tuple(replace(real.get(i, MotorProfile(i, f"仮想 M{i}")), enabled=True) for i in range(1, count + 1))


def _phrases(notes):
    first = 0
    for index, n in enumerate(notes):
        if index > first and (index - first >= 96 or n.start - notes[first].start >= 8):
            if n.start != notes[index - 1].start or index - first >= 192:
                yield first, index
                first = index
    if first < len(notes):
        yield first, len(notes)


def arrange_studio(notes, duration, profiles, style="AUTO", *, cancel=lambda: False):
    if len(profiles) not in COUNTS or len({p.id for p in profiles}) != len(profiles) or style not in STYLES:
        raise ValueError("編曲設定が無効です")
    # A voice is one original pitch at a time. Keep the strongest of duplicate detections.
    notes = tuple(sorted(notes, key=lambda n: (n.start, n.note, -n.confidence)))
    used_notes = []
    last_by_pitch = {}
    for n in notes:
        prior = last_by_pitch.get(n.note)
        if prior is not None and n.start - prior.start < .04 and prior.end > n.start:
            continue
        used_notes.append(n)
        last_by_pitch[n.note] = n
    song = as_song(used_notes, duration)
    if style == "AUTO":
        chords = Counter(round(n.start / .04) for n in used_notes)
        style = "ENSEMBLE" if len(profiles) >= 4 and any(v >= 4 for v in chords.values()) else "BALANCED"
    weights = WEIGHTS[style]
    # Give sustained bass a lane even when short accompaniment has more onsets.
    # Other roles borrow the lane when it is free.
    reserve = {}
    if len(profiles) >= 2 and style in ("BALANCED", "PIANO", "ENSEMBLE"):
        available = list(range(len(profiles)))
        for role in ("melody", "bass"):
            lane = max(available, key=lambda i: (profiles[i].role == role, -i))
            available.remove(lane)
            reserve[lane] = role
    # Each lane stores occupied-until time, prior pitch, role and source pitch.
    state = ((0, -1, "", -1),) * len(profiles)
    outcomes = {n.id: "polyphony" for n in song.notes}
    tones = []

    @lru_cache(maxsize=2048)
    def folded(motor, pitch, shift):
        return fold(profiles[motor], pitch, shift)

    for first, last in _phrases(used_notes):
        segment = used_notes[first:last]
        groups = Counter(round(n.start / .04) for n in segment)
        centers = {role: round(median(positions)) for role in ROLES
                   if (positions := [n.note for n in segment if n.voice == role])}
        beam = {state: (0., None)}
        for index in range(first, last):
            if cancel():
                raise InterruptedError
            candidate, src = used_notes[index], song.notes[index]
            role = candidate.voice or "harmony"
            if role not in ROLES:
                role = "harmony"
            length = candidate.end - candidate.start
            accent = min(1., groups[round(candidate.start / .04)] / 3 + .45 * (length < .23))
            value = weights[ROLES.index(role)] + .4 * candidate.confidence + .27 * min(1., length)
            value += weights[5] * accent
            if role == "bass" and reserve:
                value += min(1., 2 * length)
            choices = []
            for lane, p in enumerate(profiles):
                if not p.enabled or src.end_us - src.start_us < p.min_ms * 1000:
                    continue
                target = centers.get(role, candidate.note)
                anchor = folded(lane, target, p.octave_shift)
                shift = (anchor[0] - target) // 12 if anchor else p.octave_shift
                pitch = folded(lane, candidate.note, shift)
                if pitch is None:
                    continue
                note, hz = pitch
                bonus = .38 if p.role == ("accompaniment" if role == "harmony" else role) else 0.
                if reserve.get(lane) == role:
                    bonus += .6
                elif lane in reserve:
                    bonus -= .32
                if style == "PIANO":
                    bonus += .40 if (lane == 0 and role == "melody") or (lane == 1 and role == "bass") else 0.
                end = min(src.end_us, src.start_us + p.max_ms * 1000)
                tone = Tone(src.start_us, end, src, note, round(hz * 1000) / 1000, p.id, p.min_ms, p.max_ms)
                choices.append((lane, tone, value + bonus - .08 * abs(note - candidate.note) / 12))
            if not choices:
                outcomes[src.id] = "out_of_range"
                continue
            next_beam = dict(beam)
            for layout, (score, chain) in beam.items():
                if any(busy > src.start_us and source == candidate.note for busy, _, _, source in layout):
                    continue
                for lane, tone, gain in choices:
                    busy, old_pitch, old_role, old_source = layout[lane]
                    if busy > src.start_us:
                        continue
                    transition = 0.
                    if old_role and src.start_us - busy < 2_000_000:
                        if old_role == role:
                            contour = abs((tone.note - old_pitch) - (candidate.note - old_source))
                            transition = .27 - .035 * min(24, contour)
                        else:
                            transition = -.39
                    elif not old_role:
                        transition = -.02 * lane
                    updated = layout[:lane] + ((tone.end_us, tone.note, role, candidate.note),) + layout[lane + 1:]
                    total = score + gain + weights[4] * transition
                    if updated not in next_beam or total > next_beam[updated][0]:
                        next_beam[updated] = total, (chain, tone)
            ranked = sorted(next_beam.items(), key=lambda item: item[1][0], reverse=True)
            best_by_occupancy = {}
            for layout, entry in ranked:
                busy = sum(end > src.start_us for end, *_ in layout)
                best_by_occupancy.setdefault(busy, (layout, entry))
            beam = dict(ranked[:16])
            beam.update(best_by_occupancy.values())
        state, (_, chain) = max(beam.items(), key=lambda item: item[1][0])
        phrase = []
        while chain is not None:
            chain, tone = chain
            phrase.append(tone)
            outcomes[tone.source.id] = "folded" if tone.note != tone.source.number else "adopted"
        tones.extend(reversed(phrase))
    counts = Counter(outcomes.values())
    adopted = counts["adopted"] + counts["folded"]
    return Arrangement(tuple(sorted(tones, key=lambda t: (t.start_us, t.motor))),
                       Counts(len(notes), adopted, counts["folded"], counts["polyphony"],
                              counts["out_of_range"], len(notes) - len(used_notes), 0), outcomes)

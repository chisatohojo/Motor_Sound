"""Musical structure and conservative evidence matching for reference MIDI."""

from dataclasses import dataclass, replace
from itertools import groupby
from statistics import median

import numpy as np

from .profiles import NOTE_NAMES


@dataclass(frozen=True)
class Structure:
    bpm: float | None
    beats: tuple[float, ...]
    tempo_sections: tuple[tuple[float, float], ...]
    meters: tuple[int, ...]
    keys: tuple[str, ...]
    chords: tuple[tuple[float, str], ...]
    repeats: tuple[tuple[float, float], ...]


@dataclass(frozen=True)
class Reference:
    confidence: float
    transpose: int
    matched: int
    drift_seconds: float
    adjusted: tuple[int, ...]
    warning: str = ""


def _groups(notes):
    return [(key * .04, tuple(group)) for key, group in groupby(notes, key=lambda n: round(n.start / .04))]


def _beat(groups):
    if len(groups) < 5:
        return None
    differences = np.diff([at for at, _ in groups])
    candidates = np.arange(55, 181, 1)
    periods = 60 / candidates
    ratios = differences[:, None] / periods
    distance = abs(ratios * 2 - np.round(ratios * 2))
    score = np.average(np.exp(-distance**2 / .035), axis=0,
                       weights=np.minimum(differences, .9)) - .07 * abs(candidates - 112) / 55
    return float(candidates[score.argmax()]) if score.max() >= .39 else None


def _key_names(notes):
    if not notes:
        return ()
    chroma = np.bincount([n.note % 12 for n in notes], weights=[min(2, n.end - n.start) for n in notes],
                         minlength=12)
    major = (6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88)
    minor = (6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17)
    scores = [(float(chroma @ np.roll(template, root)), NOTE_NAMES[root] + quality)
              for template, quality in ((major, " major"), (minor, " minor")) for root in range(12)]
    return tuple(name for _, name in sorted(scores, reverse=True)[:2])


def structure(notes, duration):
    groups = _groups(notes)
    bpm = _beat(groups)
    keys = _key_names(notes)
    if bpm is None:
        return Structure(None, (), (), (), keys, (), ())
    period = 60 / bpm
    onsets = np.array([at for at, _ in groups])
    phase = np.angle(np.mean(np.exp(2j * np.pi * onsets / period))) * period / (2 * np.pi) % period
    beats = tuple(map(float, np.arange(phase, duration, period)))
    sections = tuple((at, tempo) for index in range(0, len(groups), 32)
                     if (tempo := _beat(groups[index:index + 32])) is not None
                     for at, _ in groups[index:index + 1])
    # Meter and chord names are candidates. They do not move the note grid.
    accents = np.zeros(len(beats) + 1)
    for at, part in groups:
        index = round((at - phase) / period)
        if 0 <= index < len(beats):
            accents[index] += max(n.strength for n in part)
    meters = tuple(sorted((3, 4), key=lambda m: max(np.mean(accents[i::m])
                                                   for i in range(m)), reverse=True)) if len(beats) >= 8 else ()
    chords, repeats, signatures = [], [], {}
    bar = period * (meters[0] if meters else 4)
    for index, entries in groupby(notes, key=lambda n: int(n.start / bar)):
        segment = tuple(entries)
        pc = {n.note % 12 for n in segment}
        if len(pc) >= 3:
            triads = [(len(pc & {root, (root + third) % 12, (root + 7) % 12}), root, third)
                      for root in range(12) for third in (3, 4)]
            matches = [item for item in triads if item[0] == 3]
            if len(matches) == 1:
                _, root, third = matches[0]
                chords.append((index * bar, NOTE_NAMES[root] + ("m" if third == 3 else "")))
        line = tuple(n.note for n in segment if n.voice == "melody")
        signature = tuple(b - a for a, b in zip(line, line[1:]))
        if len(signature) >= 3:
            first = signatures.setdefault(signature, index)
            if first != index:
                repeats.append((first * bar, index * bar))
    return Structure(bpm, beats, sections, meters, keys, tuple(chords), tuple(repeats))


def _align(audio, score, transpose, cancel, band=24):
    """Banded DTW using chroma and relative time; return one-to-one diagonal steps."""
    last = {-1: (0., None)}
    links = {}
    ratio = audio[-1][0] / max(.1, score[-1][0])
    for i, (at, notes) in enumerate(audio):
        if cancel():
            raise InterruptedError
        row = {}
        center = round(i * (len(score) - 1) / max(1, len(audio) - 1))
        ac = {n.note % 12 for n in notes}
        for j in range(max(0, center - band), min(len(score), center + band + 1)):
            rt, part = score[j]
            sc = {(n.note + transpose) % 12 for n in part}
            local = 1 - len(ac & sc) / len(ac | sc) + min(.6, abs(at - rt * ratio) * .12)
            choices = [(last.get(j - 1, (float("inf"),))[0] + local, (i - 1, j - 1)),
                       (last.get(j, (float("inf"),))[0] + .76, (i - 1, j)),
                       (row.get(j - 1, (float("inf"),))[0] + .76, (i, j - 1))]
            if i == 0 and j == 0:
                choices.append((local, (-1, -1)))
            row[j] = links[i, j] = min(choices)
        last = row
    point = len(audio) - 1, len(score) - 1
    if not np.isfinite(links[point][0]):
        return float("inf"), ()
    distance = links[point][0]
    pairs = []
    while point in links:
        previous = links[point][1]
        if previous == (point[0] - 1, point[1] - 1):
            pairs.append(point)
        point = previous
    return distance / max(len(audio), len(score)), tuple(reversed(pairs))


def assist(notes, reference, cancel=lambda: False):
    heard, score = _groups(notes), _groups(reference)
    if min(len(heard), len(score)) < 4:
        return notes, Reference(0, 0, 0, 0, (), "対応の判定に必要な音符が不足しています")
    if max(len(heard), len(score)) > 18000:
        return notes, Reference(0, 0, 0, 0, (), "参考 MIDI の照合上限を超えています")
    a = np.bincount([n.note % 12 for n in notes], minlength=12)
    b = np.bincount([n.note % 12 for n in reference], minlength=12)
    shifts = sorted(range(-6, 6), key=lambda n: (a @ np.roll(b, n), -abs(n)), reverse=True)[:3]
    cost, shift, pairs = min((distance, offset, pairs) for offset in shifts
                             for distance, pairs in (_align(heard, score, offset, cancel),))
    confidence = max(0., 1 - cost)
    if confidence < .58 or len(pairs) < .65 * max(len(heard), len(score)):
        return notes, Reference(confidence, shift, len(pairs), 0, (), "対応信頼度が低いため補正を見送りました")
    ratio = heard[-1][0] / max(.1, score[-1][0])
    residual = [(heard[i][0] - score[j][0] * ratio) for i, j in pairs]
    drift = max(abs(value - median(residual)) for value in residual)
    if drift > .65:
        return notes, Reference(confidence, shift, len(pairs), drift, (), "反復・構成差またはテンポ変動のため補正を見送りました")
    replacements = {}
    for i, j in pairs:
        at, part = heard[i]
        ref_at, ref = score[j]
        for n in part:
            candidates = [r for r in ref if r.note + shift == n.note]
            if confidence < .72 or len(candidates) != 1:
                continue
            other = candidates[0]
            target = at + (other.start - ref_at) * ratio
            if abs(target - n.start) < .022:
                replacements[n] = replace(n, start=max(0., .75 * n.start + .25 * target))
    output = tuple(sorted((replacements.get(n, n) for n in notes), key=lambda n: (n.start, n.note)))
    changed = {after for before, after in replacements.items() if before != after}
    adjusted = tuple(i for i, n in enumerate(output) if n in changed)
    return output, Reference(confidence, shift, len(pairs), drift, adjusted)

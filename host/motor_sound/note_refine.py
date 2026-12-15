"""Use pitch-band energy to align attacks and reject sustain retriggers."""

from dataclasses import replace

import numpy as np
from scipy.fft import rfft

FRAME = 256
WINDOW = 2048


def refine(samples, notes, sample_rate, mode):
    if not notes:
        return notes
    keys = sorted({n.note for n in notes})
    frames = np.lib.stride_tricks.sliding_window_view(np.pad(samples, WINDOW // 2), WINDOW)[::FRAME]
    hann = np.hanning(WINDOW).astype(np.float32)
    energy = np.empty((len(frames), len(keys)), dtype=np.float32)
    bins = (440 * 2 ** ((np.array(keys) - 69) / 12) * WINDOW / sample_rate)
    harmonics = bins[:, None] * np.arange(1, 5)
    low = np.minimum(harmonics.astype(int), WINDOW // 2 - 1)
    ratio = np.clip(harmonics - low, 0, 1).astype(np.float32)
    weights = np.array([.48, .25, .16, .11], dtype=np.float32)
    block_frames = 32
    for start in range(0, len(frames), block_frames):
        spectrum = np.abs(rfft(frames[start:start + block_frames] * hann, axis=1, workers=1))
        values = (1 - ratio) * spectrum[:, low] + ratio * spectrum[:, low + 1]
        energy[start:start + block_frames] = values @ weights
    rate = sample_rate / FRAME
    result = []
    for i, pitch in enumerate(keys):
        candidates = [note for note in notes if note.note == pitch]
        track = _boundaries(candidates, energy[:, i], rate, mode)
        result.extend(track)
    return tuple(sorted(result, key=lambda n: (n.start, n.note)))


def _boundaries(notes, energy, rate, mode):
    corrected = []
    def index(time):
        return max(0, min(len(energy) - 1, round(time * rate)))

    for note in notes:
        at = index(note.start)
        left = index(note.start - (.13 if mode == "QUALITY" else .10))
        right = max(at + 1, index(min(note.start + .11, note.end)))
        peak = float(np.max(energy[at:right], initial=0))
        preceding = energy[left:at + 1]
        prior = corrected[-1] if corrected else None
        if prior is not None and note.start - prior.end < (.18 if mode == "QUALITY" else .13):
            before = index(max(prior.start + .035, note.start - .10))
            bridge = energy[min(before, at):right]
            valley = float(np.min(bridge, initial=float("inf")))
            before_level = float(np.max(energy[index(prior.start):max(at, 1)], initial=0))
            sustained = min(before_level, peak) > 0 and valley > .40 * min(before_level, peak)
            weak_attack = peak <= before_level * 1.24 and note.confidence < .86
            if sustained and weak_attack:
                corrected[-1] = replace(prior, end=max(prior.end, note.end), strength=max(prior.strength, note.strength))
                continue
        if peak > 0 and len(preceding) > 2:
            floor = float(np.min(preceding))
            threshold = max(.18 * peak, floor + .18 * (peak - floor))
            rising = np.flatnonzero((preceding[:-1] < threshold) & (preceding[1:] >= threshold))
            if len(rising) and floor < .50 * peak:
                earlier = (left + int(rising[-1]) + 1) / rate
                strength_change = peak - floor
                if strength_change > 0 and (prior is None or earlier > prior.end - .035):
                    note = replace(note, start=min(note.start, earlier))
        if corrected and note.start < corrected[-1].end:
            corrected[-1] = replace(corrected[-1], end=note.start)
        corrected.append(note)
    return tuple(note for note in corrected if note.end - note.start >= .045)

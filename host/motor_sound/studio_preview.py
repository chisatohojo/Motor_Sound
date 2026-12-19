"""A bounded common-cursor audio renderer for Studio comparison."""

from pathlib import Path

import numpy as np
import soundfile as sf

from .profiles import midi_hz

PREVIEW_SECONDS = 30
TIMBRES = ("サイン波", "矩形波", "電子音", "モーター合成音")


def render(path, start, end, timbre, *, source=None, notes=(), tones=(), cancel=lambda: False):
    length = min(PREVIEW_SECONDS, end - start)
    if length <= 0:
        raise ValueError("試聴区間に音声がありません")
    if source is not None:
        with sf.SoundFile(source) as audio:
            audio.seek(min(audio.frames, round(start * audio.samplerate)))
            rate = audio.samplerate
            samples = audio.read(round(length * rate), dtype="float32", always_2d=True)
            if samples.shape[1] > 2:
                samples = samples.mean(axis=1, dtype=np.float32)
        if not len(samples) or not np.isfinite(samples).all():
            raise ValueError("無効な試聴区間です")
    else:
        rate = 24000
        samples = np.zeros(round(rate * length), dtype=np.float32)
        events = ((n.start, n.end, midi_hz(n.note), n.strength) for n in notes) if not tones else (
            (t.start_us / 1e6, t.end_us / 1e6, t.hz, t.source.velocity / 127) for t in tones)
        for first, last, hz, gain in events:
            if cancel():
                raise InterruptedError
            if first >= start + length or last <= start:
                continue
            a, b = max(0, round((first - start) * rate)), min(len(samples), round((last - start) * rate))
            t = np.arange(b - a) / rate + max(0, start - first)
            wave = np.sin(t * 2 * np.pi * hz)
            if timbre == "矩形波":
                wave = np.sign(wave)
            elif timbre == "電子音":
                wave = .75 * wave + .25 * np.sin(t * 4 * np.pi * hz)
            elif timbre == "モーター合成音":
                wave = .63 * wave + .25 * np.sin(t * 6 * np.pi * hz) + .12 * np.sin(t * 10 * np.pi * hz)
            envelope = np.clip(np.minimum(t, last - first - t) / .008, 0, 1)
            samples[a:b] += .14 * gain * wave * envelope
        samples /= max(1, float(np.max(np.abs(samples))) / .92)
    if cancel():
        raise InterruptedError
    sf.write(Path(path), samples, rate, format="WAV", subtype="PCM_16")
    return len(samples) / rate

"""Basic Pitch 0.4.0 CPU inference, note decoding and MIDI export."""

from dataclasses import dataclass, replace
from hashlib import sha256
from importlib.resources import files
from io import BytesIO
from math import gcd
from pathlib import Path
from time import perf_counter

import mido
import numpy as np

from .basic_pitch_decoder import output_to_notes_polyphonic
from .library import atomic_write
from .note_refine import refine

RATE = 22050
FRAME = 256
WINDOW = 43844
OVERLAP = 30
STRIDE = WINDOW - OVERLAP * FRAME
FPS = RATE // FRAME
MODEL = "Spotify Basic Pitch 0.4.0 · ICASSP 2022"
MODEL_SHA256 = "2c3c1d144bfa61ad236e92e169c13535c880469a12a047d4e73451f2c059a0ec"
OUTPUTS = ("note", "onset", "contour")
PRESETS = {"FAST": (3.0, 3.0, 1.25), "MUSIC": (5.0, 4.0, 2.35), "QUALITY": (8.0, 6.0, 3.65)}


@dataclass(frozen=True)
class Estimate:
    start: float
    end: float
    note: int
    strength: float
    confidence: float
    voice: str = ""


@dataclass(frozen=True)
class Transcription:
    notes: tuple[Estimate, ...]
    duration: float
    inference_ms: float


def convert_rate(samples, rate):
    from scipy.signal import resample_poly

    array = np.asarray(samples, dtype=np.float32)
    if array.ndim == 2:
        array = np.mean(array, axis=1, dtype=np.float32)
    if rate == RATE or not len(array):
        return array
    divisor = gcd(rate, RATE)
    return resample_poly(array, RATE // divisor, rate // divisor)


def open_audio(path):
    import soundfile as sf

    try:
        samples, rate = sf.read(path, dtype="float32", always_2d=True)
    except (OSError, RuntimeError, ValueError) as exc:
        raise ValueError(f"音声ファイルを読み込めません ({Path(path).name})。") from exc
    if not len(samples) or not np.all(np.isfinite(samples)):
        raise ValueError("音声に有効なサンプルがありません。")
    return convert_rate(samples, rate)


def frame_times(count):
    indices = np.arange(count)
    offset = ((2 * FPS * FRAME - WINDOW) / RATE) + 0.0018
    return indices * (FRAME / RATE) - (indices // (2 * FPS)) * offset


class BasicPitch:
    def __init__(self, provider="CPUExecutionProvider"):
        import onnxruntime as ort

        data = files("motor_sound").joinpath("basic_pitch.onnx").read_bytes()
        if sha256(data).hexdigest() != MODEL_SHA256:
            raise ValueError("Basic Pitch モデルの SHA-256 が一致しません。")
        settings = ort.SessionOptions()
        settings.intra_op_num_threads = 1
        settings.inter_op_num_threads = 1
        if provider not in ort.get_available_providers():
            raise ValueError(f"ONNX Runtime: {provider} は利用できません")
        self.session = ort.InferenceSession(data, settings, providers=[provider])
        if provider not in self.session.get_providers():
            raise RuntimeError(f"ONNX Runtime: {provider} を開始できません")

    def infer(self, samples, cancel=lambda: False):
        keep = int(len(samples) * FPS / RATE)
        channels = ([], [], [])
        padded = np.concatenate((np.zeros(OVERLAP * FRAME // 2, np.float32), samples))
        for index in range(0, len(padded), STRIDE):
            if cancel():
                raise InterruptedError
            window = padded[index:index + WINDOW]
            if len(window) < WINDOW:
                window = np.pad(window, (0, WINDOW - len(window)))
            result = self.session.run(["StatefulPartitionedCall:1", "StatefulPartitionedCall:2",
                                       "StatefulPartitionedCall:0"],
                                      {"serving_default_input_2:0": window.reshape(1, WINDOW, 1)})
            for array, destination in zip(result, channels):
                destination.append(array[0, OVERLAP // 2: -OVERLAP // 2])
        return {name: np.concatenate(values)[:keep] for name, values in zip(OUTPUTS, channels)}

    def transcribe(self, samples, mode="MUSIC", cancel=lambda: False, *, output=None):
        started = perf_counter()
        if output is None:
            output = self.infer(samples, cancel)
        if mode == "QUALITY":
            offset = 24
            shifted = self.infer(np.pad(samples, (offset * FRAME, 0)), cancel)
            for name in OUTPUTS:
                length = min(len(output[name]), len(shifted[name]) - offset)
                output[name][:length] = (output[name][:length] + shifted[name][offset:offset + length]) / 2
        notes = decode(output, len(samples) / RATE)
        if mode != "STANDARD":
            notes = stabilize(notes, mode)
        if mode in ("MUSIC", "QUALITY"):
            notes = refine(samples, notes, RATE, mode)
        return Transcription(notes, len(samples) / RATE, (perf_counter() - started) * 1000)


def decode(output, duration):
    energy, onsets = output["note"], output["onset"]
    if len(energy) < 3:
        return ()
    times = frame_times(len(energy))
    notes = output_to_notes_polyphonic(energy, onsets, onset_thresh=.5, frame_thresh=.3,
                                       min_note_len=11, infer_onsets=True, max_freq=None, min_freq=None)
    return tuple(sorted((Estimate(float(times[s]), min(duration, float(times[e])), int(key),
                                  float(level), float(max(level, onsets[s, key - 21])))
                         for s, e, key, level in notes if times[s] < duration),
                        key=lambda n: (n.start, n.note)))


def stabilize(notes, mode):
    if mode == "FAST":
        return notes
    merged = []
    for pitch in range(21, 109):
        prior = None
        for note in (n for n in notes if n.note == pitch):
            # Preserve a fresh attack on a repeated note, even across a short gap.
            if prior and note.start - prior.end < .065 and note.confidence < .56:
                prior = replace(prior, end=max(prior.end, note.end), strength=max(prior.strength, note.strength))
                merged[-1] = prior
            elif note.end - note.start >= .16 or note.confidence >= .45:
                merged.append(note)
                prior = note
    return tuple(sorted(merged, key=lambda n: (n.start, n.note)))


VOICE_LABELS = ("melody", "harmony", "bass", "countermelody")


def midi_bytes(notes):
    midi = mido.MidiFile(type=1, ticks_per_beat=1000)
    conductor = midi.add_track("AI transcription")
    conductor.append(mido.MetaMessage("set_tempo", tempo=1000000))
    track_groups = VOICE_LABELS if any(n.voice for n in notes) else ("transcription",)
    for channel, voice in enumerate(track_groups):
        track = midi.add_track(voice)
        events = []
        for n in notes:
            if n.voice != voice and (n.voice or channel != 0):
                continue
            begin = round(n.start * 1000)
            end = max(begin + 1, round(n.end * 1000))
            events.append((begin, 1, n.note, max(1, min(127, round(n.strength * 127)))))
            events.append((end, 0, n.note, 0))
        position = 0
        for at, on, pitch, velocity in sorted(events):
            track.append(mido.Message("note_on" if on else "note_off", channel=channel, note=pitch,
                                      time=at - position, velocity=velocity))
            position = at
    output = BytesIO()
    midi.save(file=output)
    return output.getvalue()


def save_midi(path, notes):
    atomic_write(path, midi_bytes(notes))

"""Bounded offline inference, resumable per-interval results and evidence fusion."""

import ctypes
import hashlib
import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from time import perf_counter

import numpy as np
import soundfile as sf
from scipy.ndimage import median_filter
from scipy.signal import istft, stft

from .library import atomic_write
from .music_voices import voices
from .transcription import BasicPitch, Estimate, MODEL_SHA256, RATE, convert_rate

MODES = ("STANDARD", "HIGH", "STUDIO")
MODELS = ("Basic Pitch", "FFT POLY")
CHUNK_SECONDS, CONTEXT_SECONDS = 24, 2
REVISION = 2


@dataclass(frozen=True)
class Analysis:
    original: tuple[Estimate, ...]
    corrected: tuple[Estimate, ...]
    duration: float
    provider: str
    waveform: tuple[float, ...]


def memory_available():
    if not hasattr(ctypes, "windll"):
        return None
    values = (ctypes.c_ulonglong * 8)()
    values[0] = ctypes.sizeof(values)
    # ullAvailPageFile is the smaller of system and process available commit.
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(values)):
        return values[4]
    return None


def check_memory():
    available = memory_available()
    if available is not None and available < 4 * 1024**3:
        raise MemoryError("システムのコミット余裕が4 GiB未満です。空き容量が回復してから解析を再開できます")


def file_hash(path, cancel=lambda: False):
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for block in iter(lambda: source.read(1024**2), b""):
            if cancel():
                raise InterruptedError
            digest.update(block)
    return digest.hexdigest()


def harmonic(samples):
    """FitzGerald-style harmonic/percussive soft mask on a single bounded block."""
    size = min(1024, len(samples))
    if size < 32:
        return samples
    _, _, spec = stft(samples, fs=RATE, nperseg=size, noverlap=size * 3 // 4)
    magnitude = np.abs(spec)
    h = median_filter(magnitude, size=(1, 17)) ** 2
    p = median_filter(magnitude, size=(17, 1)) ** 2
    _, audio = istft(spec * (h / (h + p + 1e-12)), fs=RATE, nperseg=size, noverlap=size * 3 // 4)
    return audio[:len(samples)].astype(np.float32)


def fft_notes(samples, cancel=lambda: False):
    from .audio_pitch import Analyzer, PitchSettings

    analyzer = Analyzer(RATE, 1, PitchSettings(mode="POLY", voices=4))
    active, notes = {}, []
    hop = round(RATE * .020)
    for offset in range(0, len(samples), hop):
        if cancel():
            raise InterruptedError
        now = min(len(samples), offset + hop) / RATE
        frame = analyzer.feed(samples[offset:offset + hop].astype(np.float32, copy=False).tobytes(), now)
        if frame is None:
            continue
        pitches = {item.note: item.confidence for item in frame.stable}
        for note in tuple(active):
            if note not in pitches:
                start, confidence = active.pop(note)
                if now - start >= .08:
                    notes.append(Estimate(start, now, note, confidence, confidence))
        for note, confidence in pitches.items():
            active.setdefault(note, (now, confidence))
    end = len(samples) / RATE
    for note, (start, confidence) in active.items():
        if end - start >= .08:
            notes.append(Estimate(start, end, note, confidence, confidence))
    return tuple(sorted(notes, key=lambda n: (n.start, n.note)))


def fuse(primary, other):
    """Average timestamps with independent support. Keep solo detections unchanged."""
    candidates = {}
    for n in other:
        candidates.setdefault(n.note, []).append(n)
    result = []
    indices = {}
    for n in primary:
        same = candidates.get(n.note, ())
        index = indices.get(n.note, 0)
        while index < len(same) and same[index].start < n.start - .045:
            index += 1
        if index < len(same) and abs(same[index].start - n.start) <= .045:
            match = same[index]
            n = replace(n, start=.75 * n.start + .25 * match.start,
                        end=.75 * n.end + .25 * match.end if abs(n.end - match.end) < .14 else n.end)
            index += 1
        indices[n.note] = index
        result.append(n)
    return tuple(sorted(result, key=lambda n: (n.start, n.note)))


def _merge_intervals(chunks):
    result = []
    for first, last, notes in chunks:
        recent = {n.note: i for i, n in enumerate(result) if n.end >= first - .12}
        for n in notes:
            if not first <= n.start < last:
                if n.start < first < n.end and n.note in recent:
                    i = recent[n.note]
                    if abs(result[i].start - n.start) < .12 or result[i].end >= first - .05:
                        result[i] = replace(result[i], end=max(result[i].end, n.end))
                continue
            if n.start < first + .12 and n.note in recent:
                i = recent[n.note]
                if abs(result[i].start - n.start) < .12:
                    result[i] = replace(result[i], end=max(result[i].end, n.end))
                    continue
            result.append(n)
    return tuple(result)


def analyze(path, cache, mode="HIGH", model="Basic Pitch", device="CPU", cancel=lambda: False,
            progress=lambda fraction, elapsed: None, *, compare_fusion=False):
    if mode not in MODES or model not in MODELS or device not in ("CPU", "CUDA"):
        raise ValueError("解析設定が無効です")
    if model == "FFT POLY" and (mode != "STANDARD" or device != "CPU"):
        raise ValueError("FFT POLY は STANDARD / CPU で比較できます")
    started = perf_counter()
    provider = {"CPU": "CPUExecutionProvider", "CUDA": "CUDAExecutionProvider"}[device]
    engine, fallback = None, False
    if device == "CUDA":
        check_memory()
        try:
            engine = BasicPitch(provider)
        except Exception:
            provider = "CPUExecutionProvider"
            fallback = True
    strategy = mode + ("-fft-fusion" if compare_fusion else "")
    signature = f"{REVISION}-{MODEL_SHA256}-{strategy}-{model}-{provider}"
    directory = Path(cache) / (file_hash(path, cancel) + "-" + signature)
    directory.mkdir(parents=True, exist_ok=True)
    original, corrected, waveform = [], [], []
    with sf.SoundFile(path) as source:
        if source.frames <= 0 or not 1 <= source.channels <= 32 or not 8000 <= source.samplerate <= 384000:
            raise ValueError("音声形式または音声長が対象範囲外です")
        rate = source.samplerate
        step = rate * CHUNK_SECONDS
        for start in range(0, source.frames, step):
            if cancel():
                raise InterruptedError
            check_memory()
            end = min(source.frames, start + step)
            left = max(0, start - rate * CONTEXT_SECONDS)
            right = min(source.frames, end + rate * CONTEXT_SECONDS)
            checkpoint = directory / f"{start}.json"
            try:
                data = json.loads(checkpoint.read_text(encoding="utf-8"))
                raw = tuple(Estimate(**n) for n in data["original"])
                fixed = tuple(Estimate(**n) for n in data["corrected"])
                envelope = data["waveform"]
            except (OSError, ValueError, KeyError, TypeError):
                source.seek(left)
                mono, levels = [], []
                for offset in range(left, right, rate // 2):
                    if cancel():
                        raise InterruptedError
                    block = source.read(min(rate // 2, right - offset), dtype="float32", always_2d=True)
                    if not np.isfinite(block).all():
                        raise ValueError("音声に無効なサンプルが含まれています")
                    mono.append(block.mean(axis=1, dtype=np.float32))
                    if start <= offset < end:
                        levels.append(float(np.abs(block[:end - offset]).max()))
                samples = convert_rate(np.concatenate(mono), rate)
                if model == "Basic Pitch":
                    if engine is None:
                        engine = BasicPitch(provider)
                    try:
                        output = engine.infer(samples, cancel)
                        raw = engine.transcribe(samples, "STANDARD", cancel, output=output).notes
                        fixed = raw if mode == "STANDARD" else engine.transcribe(samples, "QUALITY", cancel,
                                                                                  output=output).notes
                    except Exception as exc:
                        if provider != "CUDAExecutionProvider" or isinstance(exc, InterruptedError):
                            raise
                        # Resume on CPU using only checkpoints produced by that provider.
                        del engine
                        cpu = analyze(path, cache, mode, model, "CPU", cancel, progress, compare_fusion=compare_fusion)
                        return replace(cpu, provider="CPUExecutionProvider (CUDA 切替)")
                    if compare_fusion:
                        fixed = fuse(fixed, fft_notes(samples, cancel))
                else:
                    raw = fixed = fft_notes(samples, cancel)
                envelope = levels
                atomic_write(checkpoint, json.dumps({"original": [asdict(n) for n in raw],
                                                     "corrected": [asdict(n) for n in fixed],
                                                     "waveform": envelope}).encode())
            mapping = lambda notes: tuple(replace(n, start=n.start + left / rate, end=n.end + left / rate)
                                          for n in notes)
            original.append((start / rate, end / rate, mapping(raw)))
            corrected.append((start / rate, end / rate, mapping(fixed)))
            waveform.extend(envelope)
            progress(end / source.frames, perf_counter() - started)
        duration = source.frames / rate
    if cancel():
        raise InterruptedError
    execution = "CPU / FFT" if model == "FFT POLY" else provider
    if fallback:
        execution += " (CUDA 利用不可)"
    return Analysis(_merge_intervals(original), voices(_merge_intervals(corrected), "QUALITY"),
                    duration, execution, tuple(waveform))

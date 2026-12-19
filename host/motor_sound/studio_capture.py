"""Lossless Studio recording with explicit failure on any known input loss."""

from dataclasses import dataclass
from pathlib import Path
from queue import Empty, Full, Queue
from shutil import disk_usage
from tempfile import NamedTemporaryFile
from threading import Event

import numpy as np
import soundfile as sf

from .audio_capture import AudioError, loopback


@dataclass(frozen=True)
class CaptureStatus:
    seconds: float
    peak: float
    clipped: int
    waveform: tuple[float, ...]


def record(path, endpoint, stop, cancel, report=lambda status: None, *, trim=False,
           capture=loopback, queue_size=64, reserve_bytes=64 * 1024**2):
    """Run on the recording thread. Publish a new file only after a clean close."""
    path = Path(path)
    if path.suffix.lower() != ".wav" or path.exists():
        raise ValueError("未使用の WAV ファイル名を指定してください")
    if disk_usage(path.parent).free <= reserve_bytes:
        raise AudioError("録音先の空き容量が不足しています")
    queue, overflow = Queue(maxsize=queue_size), Event()

    def receive(block):
        try:
            queue.put_nowait(block)
        except Full:
            overflow.set()

    with NamedTemporaryFile(dir=path.parent, suffix=".part", delete=False) as temporary:
        partial = Path(temporary.name)
    try:
        status = _write(partial, endpoint, stop, cancel, report, trim, capture,
                        queue, receive, overflow, reserve_bytes)
        if cancel.is_set():
            raise InterruptedError
        if path.exists():
            raise FileExistsError(path)
        partial.rename(path)
        return status
    finally:
        partial.unlink(missing_ok=True)


def _write(path, endpoint, stop, cancel, report, trim, capture, queue, receive, overflow, reserve_bytes):
    sequence = frames = written = clipped = last_sound = next_check = 0
    peak, waveform = 0.0, ()
    writer = None
    try:
        with capture(endpoint, 20, receive) as (device, active):
            writer = sf.SoundFile(path, "w", device.rate, device.channels, format="RF64", subtype="FLOAT")

            def consume(block):
                nonlocal sequence, frames, written, clipped, last_sound, next_check, peak, waveform
                if block.gap or block.sequence != sequence + 1 or not block.pcm:
                    raise AudioError("録音データの欠落を検出しました")
                sequence = block.sequence
                pcm = np.frombuffer(block.pcm, dtype=np.float32).reshape(-1, device.channels)
                if not np.isfinite(pcm).all():
                    raise AudioError("録音に無効なサンプルが含まれています")
                peak = float(np.max(np.abs(pcm)))
                frames += len(pcm)
                clipped += int(np.count_nonzero(np.abs(pcm) >= 1))
                waveform = tuple(map(float, pcm[::max(1, len(pcm) // 96), 0]))
                if frames >= next_check:
                    if disk_usage(path.parent).free <= reserve_bytes:
                        raise AudioError("録音先の空き容量が不足しています")
                    next_check = frames + device.rate
                    report(CaptureStatus(frames / device.rate, peak, clipped, waveform))
                if trim:
                    audible = np.flatnonzero(np.max(np.abs(pcm), axis=1) >= .001)
                    if len(audible):
                        first = 0 if written else int(audible[0])
                        last_sound = written + int(audible[-1]) + 1 - first
                        pcm = pcm[first:]
                    elif not written:
                        return
                writer.write(pcm)
                written += len(pcm)

            while not stop.is_set() and not cancel.is_set():
                if overflow.is_set() or not active():
                    raise AudioError("再生デバイスの切断または録音バッファの欠落")
                try:
                    block = queue.get(timeout=.1)
                except Empty:
                    continue
                consume(block)
        while not queue.empty() and not cancel.is_set():
            consume(queue.get_nowait())
        if cancel.is_set():
            raise InterruptedError
        if overflow.is_set():
            raise AudioError("録音バッファの欠落を検出しました")
        if trim:
            writer.truncate(last_sound)
            written = last_sound
        if not written:
            raise AudioError("保存する音声がありません")
        return CaptureStatus(written / device.rate, peak, clipped, waveform)
    finally:
        if writer is not None:
            writer.close()

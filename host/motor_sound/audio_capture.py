"""WASAPI shared-mode loopback with bounded, in-memory delivery."""

from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
from time import monotonic


class AudioError(RuntimeError):
    pass


@dataclass(frozen=True)
class Endpoint:
    index: int
    name: str
    rate: int
    channels: int


@dataclass(frozen=True)
class AudioBlock:
    sequence: int
    pcm: bytes
    captured: float
    arrived: float
    gap: bool = False


def _backend():
    try:
        import pyaudiowpatch
    except ImportError as exc:
        raise AudioError("WASAPI Loopback には Windows と PyAudioWPatch が必要です。") from exc
    return pyaudiowpatch


def _endpoint(info):
    return Endpoint(info["index"], info["name"].removesuffix(" [Loopback]"),
                    round(info["defaultSampleRate"]), info["maxInputChannels"])


def endpoints():
    api = _backend()
    try:
        with api.PyAudio() as audio:
            devices = tuple(_endpoint(info) for info in audio.get_loopback_device_info_generator())
            try:
                default = audio.get_default_wasapi_loopback()["index"]
            except OSError:
                default = None
            return devices, default
    except OSError as exc:
        raise AudioError(f"Windows の再生デバイスを取得できません ({exc})") from exc


@contextmanager
def loopback(selection, hop_ms, receive):
    """Open only a WASAPI loopback endpoint and send PCM from its callback."""
    api = _backend()
    try:
        with api.PyAudio() as audio:
            info = (audio.get_default_wasapi_loopback() if selection is None
                    else audio.get_device_info_by_index(selection.index))
            device = _endpoint(info)
            if not info.get("isLoopbackDevice") or not device.channels or not device.rate:
                raise AudioError("WASAPI の再生デバイスを選び直してください。")
            if selection is not None and selection != device:
                raise AudioError("再生デバイスが変わりました。再検索してください。")
            sequence = 0

            def callback(pcm, frames, stamps, flags):
                nonlocal sequence
                arrived = monotonic()
                adc = stamps["input_buffer_adc_time"]
                age = max(0.0, stamps["current_time"] - adc - frames / device.rate) if adc > 0 else 0.0
                sequence += 1
                receive(AudioBlock(sequence, pcm or b"", arrived - age, arrived,
                                   bool(flags & (api.paInputOverflow | api.paInputUnderflow))))
                return None, api.paContinue

            with audio.open(format=api.paFloat32, channels=device.channels, rate=device.rate,
                            input=True, input_device_index=device.index, start=False,
                            frames_per_buffer=round(device.rate * hop_ms / 1000),
                            stream_callback=callback) as stream:
                stream.start_stream()
                yield device, stream.is_active
    except (OSError, ValueError) as exc:
        raise AudioError(f"WASAPI Loopback を続行できません ({exc})") from exc


class LatestAudio:
    """Discard old blocks on overload. A sequence gap invalidates pitch history."""

    def __init__(self):
        self.blocks = deque(maxlen=2)

    def put(self, block):
        self.blocks.append(block)

    def take(self):
        try:
            return self.blocks.popleft()
        except IndexError:
            return None

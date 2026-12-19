from contextlib import contextmanager
from threading import Event

import numpy as np
import pytest
import soundfile as sf

from motor_sound.audio_capture import AudioBlock, AudioError, Endpoint
from motor_sound.studio_capture import record


def input_source(pcm, stop, numbers=(1,), active=True):
    @contextmanager
    def capture(endpoint, hop, receive):
        for number in numbers:
            receive(AudioBlock(number, pcm.tobytes(), 0, 0))
        if active:
            stop.set()
        yield Endpoint(0, "mock", 48000, 2), lambda: active
    return capture


def test_float_capture_trims_both_ends_and_preserves_channels(tmp_path):
    pcm = np.array([[0, 0], [.3, 1], [-.2, .1], [0, 0]], np.float32)
    stop = Event()
    output = tmp_path / "録音.wav"
    status = record(output, None, stop, Event(), trim=True, capture=input_source(pcm, stop))
    data, rate = sf.read(output, dtype="float32")
    assert rate == 48000 and status.clipped == 1
    assert np.array_equal(data, pcm[1:3])


@pytest.mark.parametrize("numbers,active,capacity", [((1, 3), True, 64), ((1,), False, 64), ((1, 2), True, 1)])
def test_recording_failure_discards_file(tmp_path, numbers, active, capacity):
    stop = Event()
    source = input_source(np.ones((4, 2), np.float32), stop, numbers, active)
    with pytest.raises(AudioError):
        record(tmp_path / "test.wav", None, stop, Event(), capture=source, queue_size=capacity)
    assert not list(tmp_path.iterdir())


def test_cancel_and_disk_reserve_do_not_publish(tmp_path):
    stop, cancel = Event(), Event()
    cancel.set()
    source = input_source(np.ones((4, 2), np.float32), stop)
    with pytest.raises(InterruptedError):
        record(tmp_path / "test.wav", None, stop, cancel, capture=source)
    with pytest.raises(AudioError):
        record(tmp_path / "test.wav", None, stop, Event(), capture=source, reserve_bytes=10**18)
    assert not list(tmp_path.iterdir())

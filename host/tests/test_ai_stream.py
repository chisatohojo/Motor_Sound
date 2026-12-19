from dataclasses import replace
from threading import Event
from types import SimpleNamespace

import numpy as np
import pytest

from motor_sound.ai_live import AudioRing, Finalizer, Scheduled, Timeline
from motor_sound.ai_stream import AiOutput
from motor_sound.device import DeviceError, NoCommunication, Rejected
from motor_sound.music_voices import motor_arrangement
from motor_sound.profiles import default_profiles
from motor_sound.transcription import Estimate
from test_protocol_integration import native_rig


def source(clock, delay=3.):
    timeline = Timeline()
    timeline.arm(0)
    return SimpleNamespace(timeline=timeline, armed_at=clock(), delay=delay, cancelled=Event(), closed=Event(), error=None)


def profiles(count=3):
    return tuple(replace(p, enabled=True) for p in default_profiles()[:count])


@pytest.mark.parametrize("rate", (44100, 48000))
def test_audio_ring_wrap_keeps_exact_clock(rate):
    ring = AudioRing(rate, seconds=2)
    for seq in range(1, 901):
        ring.add(seq, np.full(rate * 2, seq, dtype=np.float32), seq * 2.)
    begin, end, data = ring.read(1.5)
    assert end == rate * 1800 and end - begin == 3 * rate // 2 and ring.position_ms == 1_800_000
    assert np.all(data == 900) and ring.data.nbytes == rate * 8
    with pytest.raises(ValueError, match="欠落"):
        ring.add(902, data, 1804.)


def test_overlap_does_not_replay_held_notes_and_keeps_repetition():
    timeline = Timeline()
    timeline.arm(0)
    finalizer = Finalizer(timeline)
    observations = ((0, 500, [(0.24, .90)]), (0, 890, [(.27, .93)]),
                    (0, 1500, [(.27, .93), (1.0, 1.22)]))
    for origin, horizon, notes in observations:
        _, plan = motor_arrangement(tuple(Estimate(a, b, 69, .9, .9) for a, b in notes), 2, profiles(1), "FAST")
        finalizer.update(origin, horizon, plan, 2)
    _, data = timeline.pending()
    assert [event.at for event in data] == [240, 1000]
    assert [event.duration for event in data] == [660, 220]


def simulate_native(duration_ms, *, delay=3.0, confirmation_ms=1400):
    with native_rig(4) as (wire, device, player):
        audio = source(device.clock, delay)
        stream = AiOutput(device, audio, profiles(), player.caps, clock=device.clock)
        at = 0
        epoch = None
        session_id = None
        snapshot = []
        while wire.now_ms <= duration_ms + round(delay * 1000):
            if at <= wire.now_ms - confirmation_ms:
                events = () if at // 100 % 19 == 18 else tuple(
                    Scheduled(at, ch, 440000 + ch * 100000, 80, 69 + ch) for ch in range(1, 4))
                audio.timeline.commit(at + 100, events)
                at += 100
            stream.update()
            if stream.started and epoch is None:
                epoch = wire.now_ms + 50
                session_id = stream.id
            if session_id is not None:
                assert stream.id == session_id
            if wire.now_ms % 60_000 == 0 and epoch:
                snapshot.append((wire.now_ms - epoch, stream.status.position, len(audio.timeline.events)))
            if len(wire.traffic) > 10000:
                wire.traffic.clear()
            wire.advance(50)
        assert stream.started and stream.id == session_id
        before = wire.measure()
        assert stream.status.position >= duration_ms - 60
        device.stop()
        assert wire.measure()[:2] == (0, 0)
        with pytest.raises(Rejected, match="SESSION"):
            device.command(f"START {stream.id}")
        return before, snapshot


def test_native_continuous_stream_and_stop():
    measured, _ = simulate_native(20_000)
    assert measured[2] > 128


@pytest.mark.parametrize("fault", ("underrun", "usb", "audio", "cancel"))
def test_native_stream_fault(fault):
    with native_rig(4) as (wire, device, player):
        audio = source(device.clock)
        audio.timeline.commit(150, (Scheduled(0, 1, 440000, 1200, 69),))
        stream = AiOutput(device, audio, profiles(), player.caps, clock=device.clock)
        while wire.now_ms <= 3050:
            stream.update()
            wire.advance(10)
        assert stream.started and wire.measure()[:2] == (1, 1)
        if fault == "underrun":
            wire.advance(150)
            with pytest.raises(DeviceError, match="バッファ"):
                stream.update()
            assert wire.measure()[:2] == (0, 0)
        elif fault == "usb":
            wire.send(b"@DROP")
            wire.disconnected = True
            wire.advance(100)
            with pytest.raises(NoCommunication):
                stream.update()
            assert wire.measure()[:2] == (0, 0)
        else:
            if fault == "audio":
                audio.error = "模擬 WASAPI 切断"
            else:
                audio.cancelled.set()
            with pytest.raises(DeviceError):
                stream.update()
            device.stop()
            assert wire.measure()[:2] == (0, 0)

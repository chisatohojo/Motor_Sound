import subprocess
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import mido
import pytest
import serial

from motor_sound.arrangement import arrange
from motor_sound.device import Device, NoCommunication, Rejected
from motor_sound.midi import read_midi
from motor_sound.player import Player, capabilities
from motor_sound.profiles import default_profiles


class NativeSerial:
    """Run the production command handler and scheduler against simulated GPIO."""

    def __init__(self, process):
        self.process = process
        self.now_ms = 0
        self.responses = bytearray()
        self.traffic = []
        self.disconnected = False
        self.delay_ms = 0

    def send(self, line):
        self.process.stdin.write(line + b"\n")
        self.process.stdin.flush()
        response = self.process.stdout.readline()
        assert response, f"Native simulator terminated during {line!r}"
        return response.rstrip(b"\r\n")

    def advance(self, milliseconds):
        self.now_ms += milliseconds
        assert self.send(f"@TIME {self.now_ms}".encode()) == b"OK"

    def measure(self):
        return tuple(map(int, self.send(b"@MEASURE").split()))

    def write(self, data):
        if self.disconnected:
            raise serial.SerialException("simulated disconnect")
        if self.delay_ms:
            self.advance(self.delay_ms)
        for line in data.splitlines():
            self.traffic.append(line.decode("ascii"))
            self.responses.extend(self.send(line) + b"\n")
        return len(data)

    def read(self, size):
        if not self.responses:
            self.advance(25)
            return b""
        data = bytes(self.responses[:size])
        del self.responses[:size]
        return data

    def close(self):
        self.process.stdin.close()
        try:
            assert self.process.wait(timeout=3) == 0
        finally:
            self.process.stdout.close()
            if self.process.poll() is None:
                self.process.kill()


@contextmanager
def native_rig(channels, *, executable=None):
    build = Path("build/native")
    name = "motor_sound_protocol_legacy" if channels == 2 else "motor_sound_protocol_sim"
    binary = executable or next((build / (name + suffix) for suffix in (".exe", "")
                   if (build / (name + suffix)).is_file()), None)
    if binary is None:
        pytest.skip("Run scripts/test.ps1 to build the native protocol simulator")
    process = subprocess.Popen([str(binary.resolve())], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    wire = NativeSerial(process)
    device = Device(wire, clock=lambda: wire.now_ms / 1000,
                    sleep=lambda seconds: wire.advance(max(1, round(seconds * 1000))))
    try:
        version = device.identify()
        firmware = "0.2.0" if channels == 2 else "0.3.0" if executable else "0.3.1"
        assert version.firmware == firmware and version.protocol == 1
        player = Player(clock=device.clock)
        player.device, player.caps = device, capabilities(device)
        yield wire, device, player
    finally:
        wire.close()

@pytest.fixture
def rig():
    with native_rig(2) as setup:
        yield setup


def prepare(path, engine):
    profiles = default_profiles()
    song = read_midi(path)
    engine.load(arrange(song, profiles), song.duration_us, profiles)
    engine.play(False)


def dense_midi(output, pairs=192):
    midi = mido.MidiFile(type=1, ticks_per_beat=500)
    for channel, sequence in enumerate(((72, 74), (60, 64))):
        track = midi.add_track(f"Voice {channel + 1}")
        for index in range(pairs):
            pitch = sequence[index % 2]
            track.append(mido.Message("note_on", channel=channel, note=pitch, velocity=75,
                                      time=0 if index == 0 else 2))
            track.append(mido.Message("note_off", channel=channel, note=pitch, time=6))
    midi.save(output)


def test_more_than_capacity_through_real_protocol(rig, tmp_path):
    wire, device, engine = rig
    assert engine.caps.capacity == 128
    path = tmp_path / "dense.mid"
    dense_midi(path)
    prepare(path, engine)
    stats = engine.content.counts
    assert stats.original == stats.adopted == 384
    for _ in range(400):
        frame = engine.update()
        if frame.state == "done":
            break
        wire.advance(10)
    assert frame.state == "done"
    adds = [(index, line) for index, line in enumerate(wire.traffic) if line.startswith("ADD ")]
    start = next(index for index, line in enumerate(wire.traffic) if line.startswith("START "))
    assert len(adds) == 384
    assert len([entry for entry in adds if entry[0] < start]) == 128
    assert sum(line == "HEARTBEAT" for line in wire.traffic) >= 6
    assert wire.measure() == (0, 0, 192), "Every pair starts exactly once and de-energizes"
    status = device.status()
    assert status.last_stop == "COMPLETE" and status.last_error == "NONE"


@pytest.mark.parametrize("fault", ["underrun", "timeout", "disconnect", "stop"])
def test_safety_stops_clear_native_queue(rig, fault):
    wire, device, _ = rig
    sid = int(device.command("BEGIN"))
    device.command(f"ADD {sid} 0 1 440000 5000")
    device.command(f"ADD {sid} 500 2 330000 200")
    device.command(f"ADV {sid} {150 if fault == 'underrun' else 5200}")
    device.command(f"START {sid}")
    wire.advance(55)
    assert wire.measure() == (1, 1, 1)
    if fault == "underrun":
        wire.advance(150)
        expected, starts = "BUFFER", 1
    elif fault == "timeout":
        wire.advance(1000)
        expected, starts = "TIMEOUT", 2
    elif fault == "disconnect":
        assert wire.send(b"@DROP") == b"OK"
        wire.disconnected = True
        with pytest.raises(NoCommunication):
            device.status()
        wire.disconnected = False
        device = Device(wire, clock=lambda: wire.now_ms / 1000)
        device.identify()
        expected, starts = "USB_LOST", 1
    else:
        device.stop()
        expected, starts = "STOP", 1
    wire.advance(900)
    assert wire.measure() == (0, 0, starts)
    status = device.status()
    assert status.last_stop == expected
    if fault == "underrun":
        assert status.last_error == "UNDERRUN"
    assert device.command("BSTAT").split()[-1] == "128"
    with pytest.raises(Rejected, match="SESSION"):
        device.command(f"START {sid}")


def test_pause_resume_seek_and_tempo_invalidate_sessions(rig):
    wire, device, engine = rig
    prepare(Path("samples/04_original.mid"), engine)
    first = engine.stream.id
    engine.update()
    wire.advance(120)
    assert engine.update().state == "playing"
    assert wire.measure() == (3, 3, 1)
    engine.pause()
    wire.advance(600)
    assert wire.measure() == (0, 0, 1)
    engine.play(False)
    second = engine.stream.id
    assert second != first and engine.window.origin_us == engine.position_us > 0
    engine.update()
    engine.move(1500000)
    third = engine.stream.id
    assert third != second and engine.window.origin_us == 1500000
    engine.update()
    engine.move(1500000, rate=150)
    current = engine.stream.id
    assert len({first, second, third, current}) == 4
    for stale in (first, second, third):
        with pytest.raises(Rejected, match="SESSION"):
            device.command(f"ADD {stale} 0 1 999000 300")
    engine.update()
    wire.advance(80)
    status = device.status()
    assert all(channel.requested_hz != 999 for channel in status.channels)
    assert wire.measure()[2] > 1
    engine.stop(emergency=True)
    stopped = wire.measure()
    wire.advance(1400)
    assert stopped == wire.measure() and stopped[:2] == (0, 0)


def test_phase1_commands_round_trip_after_new_session(rig):
    wire, device, _ = rig
    assert device.version.protocol == 1
    sid = int(device.command("BEGIN"))
    device.command(f"CLEAR {sid}")
    device.direction(1, 1)
    device.note(1, 69, 100)
    wire.advance(21)
    first = device.status().channel(1)
    assert first.direction == 1 and first.state == "playing" and first.actual_hz == pytest.approx(440)
    device.stop()
    device.sync(262, 330, 100)
    wire.advance(21)
    assert wire.measure()[:2] == (3, 3)
    device.stop()
    device.freq(2, 50, 100)
    wire.advance(21)
    assert wire.measure()[:2] == (2, 2)
    assert device.status().channel(2).requested_hz == 50


@pytest.mark.parametrize("file", sorted(Path("samples").glob("*.mid")), ids=lambda p: p.stem)
def test_each_sample_produces_playable_events(file):
    from motor_sound.player import Capability, Window

    song = read_midi(file)
    arrangement = arrange(song, default_profiles())
    window = Window(arrangement, song.duration_us, 0, 100, Capability())
    assert window.events and arrangement.counts.adopted > 0
    assert all(50000 <= event.millihz <= 1000000 and 1 <= event.duration_ms <= 5000
               for event in window.events)
    assert all(event.at_ms + event.duration_ms <= window.total_ms for event in window.events)


def test_four_voice_stress_with_serial_delay():
    with native_rig(4) as (wire, device, engine):
        profiles = tuple(replace(p, enabled=True) for p in default_profiles())
        song = read_midi(Path("samples/12_four_channel_stress.mid"))
        arrangement = arrange(song, profiles)
        assert engine.caps.channels == 4 and engine.caps.capacity == 128
        assert song.duration_us > 29_000_000
        assert arrangement.counts.adopted == 3072
        engine.load(arrangement, song.duration_us, profiles)
        wire.delay_ms = 2
        engine.play(False)
        for _ in range(3000):
            frame = engine.update()
            if frame.state == "done":
                break
            wire.advance(15)
        assert frame.state == "done"
        assert sum(line.startswith("ADD ") for line in wire.traffic) == 3072
        assert wire.measure() == (0, 0, 768)
        assert len(device.status().channels) == 4
        assert device.status().last_stop == "COMPLETE"


@pytest.mark.parametrize("fault", ["stop", "drop", "lease", "starve"])
def test_four_channels_stop_safely_and_old_session_is_rejected(fault):
    with native_rig(4) as (wire, device, engine):
        sid = int(device.command("BEGIN"))
        for channel in range(1, 5):
            device.command(f"ADD {sid} 0 {channel} {200000 * channel + 977} 5000")
        device.command(f"ADV {sid} {150 if fault == 'starve' else 5100}")
        device.command(f"START {sid}")
        wire.advance(55)
        assert wire.measure() == (15, 15, 1)
        status = device.status()
        assert [p.requested_hz for p in status.channels] == [200.977, 400.977, 600.977, 800.977]
        if fault == "stop":
            device.stop()
        elif fault == "drop":
            assert wire.send(b"@DROP") == b"OK"
            device = Device(wire, clock=lambda: wire.now_ms / 1000)
            device.identify()
        else:
            wire.advance(150 if fault == "starve" else 1000)
        assert wire.measure() == (0, 0, 1)
        assert device.status().last_stop == {
            "stop": "STOP", "drop": "USB_LOST", "lease": "TIMEOUT", "starve": "BUFFER"
        }[fault]
        with pytest.raises(Rejected, match="SESSION"):
            device.command(f"ADD {sid} 0 4 440000 100")
        assert device.command("BSTAT").split()[-1] == "128"

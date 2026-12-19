from pathlib import Path
from types import SimpleNamespace

import pytest

from motor_sound.arrangement import arrange
from motor_sound.device import DeviceError, NoCommunication, Rejected, Status
from motor_sound.midi import read_midi
from motor_sound.player import Capability, Player, Window, capabilities
from motor_sound.profiles import default_profiles
from motor_sound.worker import Worker


class Time:
    now = 0.0

    def __call__(self):
        return self.now


class BufferedDevice:
    def __init__(self, clock, cap=Capability(capacity=8)):
        self.clock, self.cap = clock, cap
        self.commands = []
        self.sid, self.horizon = 0, 0
        self.heartbeat = 0.0
        self.epoch, self.end = None, None
        self.pending = []
        self.state = "idle"
        self.version = SimpleNamespace(firmware="0.2.0")
        self.synced = True
        self.wire = SimpleNamespace(port="MOCK", close=lambda: self.commands.append("CLOSE"))
        self.checkpoint = None

    def _update(self):
        if self.epoch is None:
            return 0
        position = int((self.clock() - self.epoch) * 1000 + 1e-8)
        if position < 0:
            return 0
        if position >= self.horizon:
            self.epoch = None
            self.pending.clear()
            self.state = "done" if self.end is not None else "fault"
            return self.horizon
        self.state = "running"
        self.pending = [event for event in self.pending if event[0] > position]
        return position

    def command(self, text):
        if self.checkpoint:
            self.checkpoint()
        self.commands.append(text)
        if text == "CAPS":
            return " ".join(map(str, vars(self.cap).values()))
        position = self._update()
        name, *args = text.split()
        if name == "BEGIN":
            self.sid += 1
            self.horizon = 0
            self.end = self.epoch = None
            self.pending = []
            self.state = "filling"
            return str(self.sid)
        if name == "BSTAT":
            return f"{self.sid} {self.state} {position} {self.horizon} {self.cap.capacity - len(self.pending)}"
        sid, *values = map(int, args)
        assert sid == self.sid
        if name == "ADD":
            assert len(self.pending) < self.cap.capacity and values[0] >= self.horizon
            self.pending.append(values)
        elif name == "ADV":
            self.horizon = values[0]
        elif name == "END":
            self.end = self.horizon = values[0]
        elif name == "START":
            assert self.horizon >= self.cap.prefill_ms or self.end is not None
            self.epoch = self.clock() + self.cap.lead_ms / 1000
            self.state = "armed"
        else:
            raise AssertionError(text)
        return ""

    def heartbeat_if_due(self):
        if self.clock() >= self.heartbeat:
            self.commands.append("HEARTBEAT")
            self.heartbeat = self.clock() + 0.25

    def status(self):
        self.commands.append("STATUS")
        return Status(150000000, "BUFFER" if self.state == "fault" else "STOP",
                      "UNDERRUN" if self.state == "fault" else "NONE", ())

    def direction(self, channel, direction):
        self.commands.append(f"DIR {channel} {direction}")

    def stop(self):
        self.commands.append("STOP")
        self.state = "stopped"
        self.epoch = None
        self.pending.clear()


def content(name="04_original"):
    song = read_midi(Path("samples") / f"{name}.mid")
    profiles = default_profiles()
    return arrange(song, profiles), song.duration_us, profiles


@pytest.fixture
def player():
    clock = Time()
    engine = Player(clock=clock)
    engine.load(*content())
    return engine, clock


def test_send_ahead_and_play_to_end(player):
    engine, clock = player
    board = BufferedDevice(clock, Capability(capacity=5))
    engine.device = board
    engine.caps = capabilities(board)
    engine.play(False)
    for index in range(1, 500):
        clock.now = index / 100
        frame = engine.update()
        if frame.state == "done":
            break
    assert frame.state == "done"
    assert board.commands.count("START 1") == 1
    start = board.commands.index("START 1")
    assert "ADD 1 0 1 523251 224" in board.commands[:start]
    assert any(command.startswith("ADV 1 ") for command in board.commands[:start])
    assert len([c for c in board.commands if c.startswith("ADD 1 ")]) == 18
    assert board.commands.count("HEARTBEAT") >= 8
    assert board.state == "done" and not board.pending


def test_preview_pause_resume_seek_speed_stop(player):
    engine, clock = player
    engine.play(True)
    clock.now = 0.15
    frame = engine.update()
    assert 149000 <= frame.position_us <= 150000 and frame.events
    engine.pause()
    clock.now = 2.0
    assert engine.update().position_us == frame.position_us
    engine.play(True)
    engine.move(1000000, rate=150)
    clock.now = 2.2
    assert abs(engine.update().position_us - 1300000) <= 1500
    engine.stop()
    assert engine.update().state == "idle" and engine.position_us == 0


def test_live_pause_seek_and_speed_use_new_sessions(player):
    engine, clock = player
    board = BufferedDevice(clock)
    engine.device, engine.caps = board, board.cap
    engine.play(False)
    engine.update()
    engine.pause()
    assert board.commands[-1] == "STOP"
    engine.play(False)
    assert board.sid == 2
    engine.move(500000)
    assert board.sid == 3
    engine.move(750000, 200)
    assert board.sid == 4 and engine.window.rate == 200
    engine.stop(emergency=True)
    assert board.state == "stopped"


def test_preview_loop_starts_fresh_window(player):
    engine, clock = player
    engine.loop = True
    engine.play(True)
    first = engine.window
    clock.now = engine.duration_us / 1e6 + 0.05
    frame = engine.update()
    assert frame.state == "playing" and frame.position_us == 0
    assert engine.window is not first


def test_long_note_clips_at_wall_time_even_after_seek():
    arrangement, duration, _ = content("08_long_note")
    window = Window(arrangement, duration, 0, 100, Capability())
    assert window.truncated == 1 and window.events[0].duration_ms == 5000
    assert not Window(arrangement, duration, 5500000, 100, Capability()).sounding(0)
    assert Window(arrangement, duration, 0, 200, Capability()).events[0].duration_ms == 3500
    assert Window(arrangement, duration, 2000000, 100, Capability()).events[0].duration_ms == 3000


def test_firmware_capability_mismatch():
    class OldFirmware:
        def command(self, _):
            raise Rejected("ERR COMMAND")

    with pytest.raises(DeviceError, match="0.2.0"):
        capabilities(OldFirmware())
    board = BufferedDevice(Time(), Capability(api=2))
    with pytest.raises(DeviceError, match="対応していません"):
        capabilities(board)


def test_stream_reports_underrun_and_link_error(player):
    engine, clock = player
    board = BufferedDevice(clock, Capability(capacity=5))
    engine.device, engine.caps = board, board.cap
    engine.play(False)
    engine.update()
    clock.now = 1.5
    # The worker stops the device before querying retained fault details.
    with pytest.raises(DeviceError, match="BSTAT=fault"):
        engine.update()
    engine.stop(emergency=True)
    assert board.commands[-1] == "STOP"
    engine.play(False)
    def lost(_):
        raise NoCommunication("切断")
    board.command = lost
    with pytest.raises(NoCommunication, match="切断"):
        engine.update()


def test_worker_closes_with_stop():
    board = BufferedDevice(Time())
    worker = Worker(connector=lambda *_: board)
    try:
        worker.submit("connect", "MOCK")
        while True:
            kind, value = worker.messages.get(timeout=2)
            if kind == "connection" and value:
                break
        worker.submit("load", *content())
        worker.submit("play")
        while True:
            kind, value = worker.messages.get(timeout=2)
            if kind == "frame" and value.state == "buffering":
                break
    finally:
        worker.submit("close")
        assert worker.closed.wait(2)
    assert board.commands[-2:] == ["STOP", "CLOSE"]

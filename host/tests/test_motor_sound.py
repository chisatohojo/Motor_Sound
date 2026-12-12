import csv
import json
from dataclasses import asdict, replace
from types import SimpleNamespace

import pytest
import serial

from motor_sound import cli
from motor_sound.device import Channel, Device, DeviceError, Rejected, connect, parse_status, session
from motor_sound.diagnostics import RATINGS, SWEEP_HZ, TEST_IDS, hardware_test, semitones, sweep


class Clock:
    now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class MockSerial:
    def __init__(self, clock, *, identity="Motor_Sound 1", drop_at=None):
        self.clock = clock
        self.identity = identity
        self.drop_at = drop_at
        self.lines = []
        self.received = bytearray()
        self.closed = False
        self.ignore = set()
        self.channels = [Channel(i, "idle", 0, 0, 0, 0, 0, 0, 0) for i in (1, 2)]
        self.starts = [0.0, 0.0]
        self.lease = 0.0
        self.last_stop = "BOOT"

    def update(self):
        if self.drop_at is not None and self.clock() >= self.drop_at:
            raise serial.SerialException("USB mock disconnected")
        active = any(ch.state != "idle" for ch in self.channels)
        if active and self.clock() >= self.lease:
            self.channels = [replace(ch, state="idle") for ch in self.channels]
            self.last_stop = "TIMEOUT"
        for i, ch in enumerate(self.channels):
            if ch.state == "idle":
                continue
            if self.clock() >= self.starts[i] + ch.duration_ms / 1000:
                self.channels[i] = replace(ch, state="idle")
                self.last_stop = "COMPLETE"
            elif self.clock() >= self.starts[i]:
                self.channels[i] = replace(ch, state="playing")

    def start(self, channel, hz, ms):
        if all(ch.state == "idle" for ch in self.channels):
            self.lease = self.clock() + 1
        self.starts[channel - 1] = self.clock() + 0.02
        self.channels[channel - 1] = Channel(
            channel, "pending", self.channels[channel - 1].direction, ms, hz, hz + 0.001, 0.001, 160, 15000,
        )

    def write(self, data):
        self.update()
        for line in data.decode("ascii").splitlines():
            if not line:
                continue
            self.lines.append((self.clock(), line))
            if line in self.ignore:
                continue
            name, *args = line.split()
            payload = f"OK {name}"
            if name == "PING":
                payload = f"OK PONG {self.identity}"
            elif name == "VERSION":
                payload += " 0.1.0 1 250 1000"
            elif name == "HEARTBEAT":
                self.lease = self.clock() + 1
            elif name == "FREQ":
                channel, hz, ms = args
                if 50 <= float(hz) <= 1000 and 1 <= int(ms) <= 5000:
                    self.start(int(channel), float(hz), int(ms))
                else:
                    payload = "ERR RANGE"
            elif name == "NOTE":
                channel, note, ms = map(int, args)
                self.start(channel, semitones(note, note)[0], ms)
            elif name == "SYNC":
                for channel, hz in enumerate(args[:2], 1):
                    self.start(channel, float(hz), int(args[2]))
            elif name == "DIR":
                channel, direction = map(int, args)
                self.channels[channel - 1] = replace(
                    self.channels[channel - 1], direction=direction, state="idle"
                )
                self.last_stop = "DIR"
            elif name == "STOP":
                self.channels = [replace(ch, state="idle") for ch in self.channels]
                self.last_stop = "STOP"
            elif name == "STATUS":
                payload += " " + json.dumps({
                    "clock_hz": 150000000, "last_stop": self.last_stop, "last_error": "NONE",
                    "channels": [asdict(ch) for ch in self.channels],
                })
            self.received.extend((payload + "\r\n").encode("ascii"))
        return len(data)

    def read(self, size):
        if not self.received:
            self.clock.sleep(0.025)
            return b""
        data = self.received[:size]
        del self.received[:size]
        return data

    def close(self):
        self.closed = True


@pytest.fixture
def model():
    clock = Clock()
    wire = MockSerial(clock)
    device = Device(wire, clock=clock, sleep=clock.sleep)
    device.identify()
    return device, wire


def commands(wire):
    return [line for _, line in wire.lines]


def test_auto_port_selection_only_probes_matching_usb_ids():
    ports = [
        SimpleNamespace(device="COM4", vid=0x2341, pid=9),
        SimpleNamespace(device="COM5", vid=0x2E8A, pid=9),
        SimpleNamespace(device="COM6", vid=0x2E8A, pid=9),
    ]
    wrong = MockSerial(Clock(), identity="other 1")
    correct = MockSerial(Clock())
    wires = {"COM5": wrong, "COM6": correct}
    device = connect(factory=lambda port, **kw: wires[port], list_comports=lambda: ports)
    assert device.wire is correct
    assert commands(wrong) == ["PING"]
    assert wrong.closed
    assert commands(correct) == ["PING", "VERSION"]
    device.wire.close()


def test_explicit_unidentified_port_gets_no_action():
    wire = MockSerial(Clock(), identity="not the board")
    with pytest.raises(DeviceError, match="識別"):
        connect("COM7", factory=lambda port, **kw: wire)
    assert commands(wire) == ["PING"] and wire.closed


def test_ambiguous_auto_port_selection_closes_candidates():
    wires = {f"COM{number}": MockSerial(Clock()) for number in (1, 2)}
    ports = [SimpleNamespace(device=port, vid=0x2E8A, pid=9) for port in wires]
    with pytest.raises(DeviceError, match="複数"):
        connect(factory=lambda port, **kw: wires[port], list_comports=lambda: ports)
    assert all(wire.closed and commands(wire) == ["PING", "VERSION"] for wire in wires.values())


def test_commands_status_and_direction(model):
    device, wire = model
    device.direction(1, 1)
    device.freq(1, 440.125, 5000)
    device.note(2, 69, 500)
    device.sync(262, 330, 2000)
    result = device.status()
    assert commands(wire) == [
        "PING", "VERSION", "DIR 1 1", "HEARTBEAT", "FREQ 1 440.125 5000",
        "NOTE 2 69 500", "SYNC 262 330 2000", "STATUS",
    ]
    assert device.version.protocol == 1 and result.clock_hz == 150000000
    assert result.channel(1).direction == 1
    assert result.channel(2).actual_hz == pytest.approx(330.001)


@pytest.mark.parametrize("data", ["{", "{}", '{"channels":[{},{}]}', '{"clock_hz":NaN}'])
def test_invalid_status(data):
    with pytest.raises(DeviceError, match="STATUS"):
        parse_status(data)


def test_device_error_keeps_connection_for_valid_frame(model):
    device, wire = model
    with pytest.raises(Rejected, match="ERR RANGE"):
        device.freq(1, 49, 1000)
    assert device.status().last_stop == "BOOT"
    assert commands(wire)[-1] == "STATUS"


def test_protocol_timeout_triggers_stop_even_without_framed_reply(model):
    device, wire = model
    wire.ignore.add("STATUS")
    with pytest.raises(DeviceError, match="応答がありません"):
        with session(connector=lambda *_: device):
            device.freq(1, 440, 5000)
            device.status()
    assert device.clock() >= 0.45
    assert commands(wire)[-1] == "STOP"
    assert wire.closed


def test_ctrl_c_issues_stop_and_closes_wire(model):
    device, wire = model
    with pytest.raises(KeyboardInterrupt):
        with session(connector=lambda *_: device):
            device.note(2, 69, 5000)
            raise KeyboardInterrupt
    assert commands(wire)[-1] == "STOP"
    assert wire.closed


def test_heartbeat_continues_through_long_note(model):
    device, wire = model
    device.note(1, 69, 1500)
    result = device.wait_idle((1,), 1500)
    assert result.last_stop == "COMPLETE"
    beats = [time for time, command in wire.lines if command == "HEARTBEAT"]
    assert len(beats) >= 6 and beats[0] == 0
    assert all(later - earlier == pytest.approx(0.25) for earlier, later in zip(beats, beats[1:]))


def test_cli_logs_traffic_and_stops_on_exit(model, monkeypatch, tmp_path, capsys):
    device, wire = model
    def fake_session(port, logger):
        assert port == "COM11"
        device.log = logger
        return session(connector=lambda *_: device, log=logger)

    monkeypatch.setattr(cli, "session", fake_session)
    logfile = tmp_path / "communication.log"
    assert cli.main(["--port", "COM11", "--log", str(logfile), "--verbose", "freq", "1", "440", "100"]) == 0
    logs = logfile.read_text(encoding="utf-8")
    output = capsys.readouterr()
    assert "TX FREQ 1 440 100" in logs and "RX OK STOP" in logs
    assert "TX STATUS" in output.err and json.loads(output.out)["last_stop"] == "COMPLETE"
    assert wire.closed


def test_sweep_csv_semitones_and_ratings(model, tmp_path):
    device, wire = model
    output = tmp_path / "results.csv"
    assert len(SWEEP_HZ) == 17 and SWEEP_HZ[0] == 50 and SWEEP_HZ[-1] == 1000
    points = semitones(69, 71)
    assert points[0] == 440 and points[1] / points[0] == pytest.approx(2 ** (1 / 12))
    with pytest.raises(ValueError):
        semitones(80, 70)
    sweep(device, output, 2, points, 100, 250, 1,
          review=lambda ch: (RATINGS[2], "観察"))
    with output.open(encoding="utf-8-sig", newline="") as stream:
        result = list(csv.DictReader(stream))
    assert len(result) == 3
    assert result[0]["direction"] == "1" and result[0]["channel"] == "2"
    assert result[0]["rating"] == RATINGS[2] and result[0]["notes"] == "観察"
    assert float(result[0]["error_hz"]) == pytest.approx(0.001)
    assert float(result[-1]["requested_hz"]) == pytest.approx(points[-1])
    starts = [time for time, line in wire.lines if line.startswith("FREQ")]
    assert starts[1] - starts[0] >= 0.35
    with pytest.raises(FileExistsError):
        sweep(device, output, 2, points, 100, 250)
    assert len([line for line in commands(wire) if line.startswith("FREQ")]) == 3


def test_sweep_keeps_row_if_rating_interrupted(model, tmp_path):
    device, _ = model
    output = tmp_path / "interrupted.csv"

    def interrupt(_):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        sweep(device, output, 1, (50, 65), 100, 0, review=interrupt)
    with output.open(encoding="utf-8-sig", newline="") as stream:
        row, = csv.DictReader(stream)
    assert row["rating"] == RATINGS[-1] and row["requested_hz"] == "50.0"


@pytest.mark.parametrize("test_id", TEST_IDS)
def test_hardware_modes_with_mock_serial(model, test_id):
    device, wire = model
    messages = []
    if test_id == "T12":
        wire.drop_at = 0.4
    hardware_test(device, test_id, report=messages.append)
    assert messages
    if test_id == "T09":
        assert sum(line.startswith("NOTE 1 ") for line in commands(wire)) == 8
        assert sum(line.startswith("NOTE 2 ") for line in commands(wire)) == 8
    elif test_id == "T10":
        assert wire.last_stop == "STOP"
    elif test_id == "T11":
        assert wire.last_stop == "TIMEOUT"
        assert commands(wire).count("HEARTBEAT") == 1
    elif test_id == "T12":
        assert "通信断を検出" in messages[-1]

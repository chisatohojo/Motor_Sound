import csv
import time

import pytest

from motor_sound.device import Device
from motor_sound.diagnostics import RATINGS
from test_gui import gui, pump
from test_motor_sound import MockSerial


class SweepSerial(MockSerial):
    def write(self, data):
        if data == b"CAPS\n":
            self.received.extend(b"OK CAPS 1 2 128 50000 1000000 5000 50 100 86400000\n")
            return len(data)
        return super().write(data)


@pytest.fixture
def rig(gui, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    root, new = gui
    elapsed = [0]
    clock = lambda: time.monotonic() + elapsed[0]
    wire = SweepSerial(clock)
    device = Device(wire, clock=clock)
    device.identify()
    app = new(False, connector=lambda *_: device, ports=lambda: [])
    app.connect("MOCK")
    pump(root, lambda: app.connected)
    for key, value in {"start": "440", "end": "500", "step": "30", "ms": "60", "rest": "30"}.items():
        app.scan_vars[key].set(value)
    return root, app, wire, elapsed


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def played(wire):
    return [(stamp, float(line.split()[2])) for stamp, line in wire.lines if line.startswith("FREQ ")]


def start(app, rated=True):
    app.rated.set(rated)
    app.scan_buttons[1].invoke()
    assert app.sweep_output is not None
    return app.sweep_output


@pytest.mark.parametrize("rated", [False, True])
def test_three_tones_and_csv(rig, rated):
    root, app, wire, _ = rig
    path = start(app, rated)
    if rated:
        for i, hz in enumerate((440, 470, 500)):
            pump(root, lambda: app.rating_token is not None and f"{hz} Hz" in app.sweep_feedback.get())
            assert app.rate_button.instate(["!disabled"])
            assert all(channel.state == "idle" for channel in wire.channels)
            assert len(played(wire)) == i + 1
            app.sweep_rating.set(RATINGS[i])
            app.sweep_notes.set(f"観察 {hz}")
            app.rate_button.invoke()
            assert app.rate_button.instate(["disabled"])
    pump(root, lambda: app.sweep_feedback.get().startswith("スイープ完了"))
    assert app.rate_button.instate(["disabled"])
    assert [hz for _, hz in played(wire)] == [440, 470, 500]
    result = rows(path)
    assert [float(row["requested_hz"]) for row in result] == [440, 470, 500]
    assert [row["rating"] for row in result] == (list(RATINGS[:3]) if rated else [RATINGS[-1]] * 3)
    assert [row["notes"] for row in result] == ([f"観察 {hz}" for hz in (440, 470, 500)] if rated else [""] * 3)


def test_rating_wait_survives_eleven_seconds_and_refreshes_heartbeat(rig):
    root, app, wire, elapsed = rig
    start(app)
    pump(root, lambda: app.rating_token is not None)
    initial = played(wire)[0][0]
    queries = sum(line == "STATUS" for _, line in wire.lines)
    elapsed[0] += 11
    pump(root, lambda: sum(line == "STATUS" for _, line in wire.lines) > queries)
    assert len(played(wire)) == 1 and all(ch.state == "idle" for ch in wire.channels)
    assert not any(t > initial + 10 and line == "HEARTBEAT" for t, line in wire.lines)
    app.rate_button.invoke()
    pump(root, lambda: len(played(wire)) == 2)
    second = played(wire)[1][0]
    assert second - initial >= 11
    assert any(initial + 10 < stamp <= second and line == "HEARTBEAT" for stamp, line in wire.lines)


@pytest.mark.parametrize("phase", ["playing", "rating", "rest"])
def test_stop_at_each_phase(rig, phase):
    root, app, wire, _ = rig
    if phase == "playing":
        app.scan_vars["ms"].set("2000")
    app.scan_vars["rest"].set("5000")
    path = start(app)
    if phase == "playing":
        pump(root, lambda: len(played(wire)) == 1 and "発音中" in app.sweep_feedback.get())
    else:
        pump(root, lambda: app.rating_token is not None)
        if phase == "rest":
            app.rate_button.invoke()
            pump(root, lambda: "休止中" in app.sweep_feedback.get())
    app.stop()
    pump(root, lambda: not app.diagnostic_running)
    assert app.sweep_feedback.get() == "ユーザーによる停止"
    assert app.rate_button.instate(["disabled"])
    assert [hz for _, hz in played(wire)] == [440]
    assert wire.lines[-1][1] == "STOP"
    assert all(channel.state == "idle" for channel in wire.channels)
    assert len(rows(path)) == (0 if phase == "playing" else 1)


@pytest.mark.parametrize("action", ["close", "unplug", "disconnect"])
def test_rating_wait_close_or_disconnect(rig, action):
    root, app, wire, _ = rig
    path = start(app)
    pump(root, lambda: app.rating_token is not None)
    if action == "close":
        app.close()
        assert app.worker.closed.wait(2)
    elif action == "unplug":
        wire.drop_at = wire.clock()
        pump(root, lambda: not app.connected and not app.diagnostic_running)
        assert "通信" in app.sweep_feedback.get()
    else:
        app.disconnect()
        pump(root, lambda: not app.connected and not app.diagnostic_running)
        assert "切断" in app.sweep_feedback.get()
    assert wire.closed
    if action != "unplug":
        assert wire.lines[-1][1] == "STOP"
    assert [hz for _, hz in played(wire)] == [440]
    assert rows(path)[0]["rating"] == RATINGS[-1]


def test_restart_rejects_old_input_and_late_gui_message(rig):
    root, app, wire, _ = rig
    old_path = start(app)
    pump(root, lambda: app.rating_token is not None)
    old_token = app.rating_token
    old_sample = wire.channels[0]
    app.stop()
    pump(root, lambda: not app.diagnostic_running)
    app.worker.emit("sweep_sample", (old_path, old_token, old_sample))
    root.update()
    assert app.rate_button.instate(["disabled"])
    path = start(app)
    pump(root, lambda: app.rating_token is not None)
    assert not app.worker.rating(old_token, RATINGS[3], "old")
    app.worker.emit("sweep_sample", (old_path, old_token, old_sample))
    token = app.rating_token
    for hz in (440, 470, 500):
        pump(root, lambda: app.rating_token is not None and f"{hz} Hz" in app.sweep_feedback.get())
        if hz == 440:
            assert app.rating_token is token
        app.sweep_rating.set(RATINGS[0])
        app.sweep_notes.set("new")
        app.rate_button.invoke()
        assert not app.worker.rating(token, RATINGS[3], "duplicate")
    pump(root, lambda: app.sweep_feedback.get().startswith("スイープ完了"))
    assert [row["notes"] for row in rows(path)] == ["new"] * 3
    assert rows(old_path)[0]["notes"] == ""

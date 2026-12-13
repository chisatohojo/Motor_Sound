import threading
import time
import tkinter as tk
from pathlib import Path

import pytest

from motor_sound.device import DeviceError
from motor_sound.gui import App
from motor_sound.profiles import load_player_settings, load_profiles
from motor_sound.worker import Worker
from test_player import BufferedDevice


def pump(root, predicate):
    deadline = time.monotonic() + 3
    while not predicate():
        assert time.monotonic() < deadline
        root.update()
        time.sleep(0.01)


@pytest.fixture
def gui(tmp_path):
    try:
        root = tk.Tk()
    except tk.TclError as error:
        pytest.skip(f"Tk display unavailable: {error}")
    root.withdraw()
    apps = []

    def new(preview, *, connector, ports):
        instance = App(root, preview=preview, profile_path=tmp_path / "settings.json",
                       worker=Worker(connector=connector, ports=ports))
        apps.append(instance)
        return instance

    yield root, new
    for app in apps:
        app.close()
        assert app.worker.closed.wait(2)
    root.update()


def test_gui_loads_sample_and_controls_preview_with_no_serial(gui):
    root, new = gui
    calls = []

    def forbidden(*args):
        calls.append(args)
        raise DeviceError("Preview must never access COM.")

    app = new(True, connector=forbidden, ports=forbidden)
    app.load(Path("samples/04_original.mid"))
    pump(root, lambda: app.ready)
    assert app.song.name == "04_original.mid"
    assert "音符 18" in app.song_stats.get()
    assert "実機出力なし" in app.banner.get()
    app.play_button.invoke()
    pump(root, lambda: app.frame.state == "playing" and bool(app.frame.events))
    assert "仮想発音" in app.motor_cards[1].get()
    app.play_button.invoke()
    pump(root, lambda: app.frame.state == "paused")
    app.seek.set(1.25)
    app.change_seek(None)
    pump(root, lambda: app.frame.position_us == 1250000)
    app.speed.set(150)
    app.change_speed(None)
    app.play_button.invoke()
    pump(root, lambda: app.frame.position_us > 1250000)
    assert "150%" in app.tempo_text.get()
    app.stop()
    pump(root, lambda: app.frame.state == "idle" and app.frame.position_us == 0)
    assert not calls


def test_gui_empty_ports_manual_error_and_profile_save(gui):
    root, new = gui
    attempts = []

    def connector(port, _):
        attempts.append(port)
        raise DeviceError("識別応答がありません")

    app = new(False, connector=connector, ports=lambda: [])
    pump(root, lambda: app.connection.get() == "COM ポート未検出")
    app.port.set("COM77")
    app.connect(app.port.get())
    pump(root, lambda: "識別応答" in app.error.get())
    assert attempts == ["COM77"]
    assert "disabled" == str(app.play_button.cget("state"))
    app.profile_vars["name"].set("旋律用")
    app.profile_vars["octave_shift"].set("1")
    app.mode.set("TRACK")
    app.route_fields[1][0].set("2")
    app.apply_settings()
    profile = load_profiles(app.profile_path)[0]
    assert profile.name == "旋律用" and profile.octave_shift == 1
    assert load_player_settings(app.profile_path)["routes"][0]["track"] == 2


def test_gui_stop_is_responsive_during_serial_request(gui):
    root, new = gui
    transmitting = threading.Event()
    release = threading.Event()

    class SlowDevice(BufferedDevice):
        def command(self, text):
            if text.startswith("ADD") and not transmitting.is_set():
                transmitting.set()
                release.wait(2)
            return super().command(text)

    board = SlowDevice(time.monotonic)
    app = new(False, connector=lambda *_: board, ports=lambda: [])
    try:
        app.connect("MOCK")
        pump(root, lambda: app.connected)
        app.load(Path("samples/04_original.mid"))
        pump(root, lambda: app.ready)
        app.play_button.invoke()
        pump(root, transmitting.is_set)
        responsive = []
        root.after(10, lambda: responsive.append(True))
        app.stop()
        pump(root, lambda: bool(responsive))
        sent = board.commands.count("STOP")
        release.set()
        pump(root, lambda: board.commands.count("STOP") > sent)
        assert not any(command.startswith("START") for command in board.commands)
    finally:
        release.set()


def test_four_voice_gui_preview(gui):
    root, new = gui
    calls = []

    def forbidden(*_):
        calls.append(True)
        raise AssertionError("preview opened serial")

    app = new(True, connector=forbidden, ports=forbidden)
    assert set(app.motor_cards) == {1, 2, 3, 4}
    app.toggle_motor(3, True)
    app.toggle_motor(4, True)
    app.load(Path("samples/09_quartet.mid"))
    pump(root, lambda: app.ready)
    app.play_or_pause()
    pump(root, lambda: len(app.frame.events) == 4)
    assert not calls
    assert len(app.timeline_lanes) == 4
    assert all("仮想発音" in var.get() for var in app.motor_cards.values())

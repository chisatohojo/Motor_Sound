import threading
from pathlib import Path

import mido

from motor_sound import gui as screen
from motor_sound.library import inspect_song
from test_gui import gui, pump


def song(path, pitch):
    midi = mido.MidiFile(type=0)
    track = midi.add_track()
    track.extend([mido.Message("note_on", note=pitch, velocity=90),
                  mido.Message("note_off", note=pitch, time=150)])
    midi.save(path)
    return path


def prepare(gui, tmp_path):
    root, new = gui

    def forbidden(*_):
        raise AssertionError("Preview queried serial")

    app = new(True, connector=forbidden, ports=lambda: [])
    first = app.library.register(*inspect_song(song(tmp_path / "一曲目.mid", 60)))
    second = app.library.register(*inspect_song(song(tmp_path / "二曲目.mid", 64)))
    return root, app, first, second


def test_playlist_advances_and_finishes_idle(gui, tmp_path):
    root, app, first, second = prepare(gui, tmp_path)
    assert len(app.tabs.tabs()) == 5
    app.start_playlist((first, second))
    pump(root, lambda: app.queue_token is None and app.song_key == second)
    assert app.library.data["recent"][:2] == [second, first]
    assert app.frame.state in ("done", "playing")
    pump(root, lambda: app.frame.state == "done")


def test_stop_cancels_even_a_next_song_preparing_in_background(gui, tmp_path, monkeypatch):
    root, app, first, second = prepare(gui, tmp_path)
    entered, release = threading.Event(), threading.Event()
    read = screen.read_midi

    def delayed(path):
        if path.name == "二曲目.mid":
            entered.set()
            release.wait(2)
        return read(path)

    monkeypatch.setattr(screen, "read_midi", delayed)
    try:
        app.start_playlist((first, second))
        pump(root, entered.is_set)
        app.stop()
        release.set()
        pump(root, lambda: not app.pending_analysis)
        pump(root, lambda: app.frame.state == "idle")
        assert app.queue_token is None and second not in app.library.data["recent"]
    finally:
        release.set()


def test_song_settings_do_not_activate_disabled_live_motor(gui, tmp_path):
    root, app, first, _ = prepare(gui, tmp_path)
    assert app.live_enabled == {1, 2, 3}
    app.toggle_motor(4, True)
    assert 4 not in app.live_enabled
    app.preview.set(False)
    app.change_mode()
    assert all(not profile.enabled for profile in app.profiles if profile.id == 4)
    app.library.songs[first]["settings"] = {"motors": [1, 2, 3, 4], "rate": 125, "memo": "保存済"}
    app.set_channel_count(4)
    app.load(app.library.path_for(first))
    pump(root, lambda: app.ready)
    assert app.song_memo.get() == "保存済" and app.speed.get() == 125
    assert {p.id for p in app.profiles if p.enabled} == {1, 2, 3}
    assert not app.frame.events


def test_communication_error_ends_playlist(gui, tmp_path):
    root, app, first, second = prepare(gui, tmp_path)
    app.loop.set(True)
    app.start_playlist((first, second))
    pump(root, lambda: app.frame.state == "playing")
    # The serial worker reports an error only after taking its safe-stop path.
    app.worker.submit("stop")
    app.worker.emit("error", "模擬切断")
    pump(root, lambda: app.queue_token is None and app.frame.state == "idle")
    assert second not in app.library.data["recent"]

import threading
from dataclasses import replace
from pathlib import Path

import mido
import pytest

from motor_sound import gui as screen
from motor_sound.library import inspect_song
from motor_sound.profiles import default_profiles, load_profiles, save_profiles
from test_gui import gui, pump


def song(path, pitch, length=150):
    midi = mido.MidiFile(type=0)
    track = midi.add_track()
    track.extend([mido.Message("note_on", note=pitch, velocity=90),
                  mido.Message("note_off", note=pitch, time=length)])
    midi.save(path)
    return path


def prepare(gui, tmp_path, first_length=150):
    root, new = gui

    def forbidden(*_):
        raise AssertionError("Preview queried serial")

    app = new(True, connector=forbidden, ports=lambda: [])
    first = app.library.register(*inspect_song(song(tmp_path / "一曲目.mid", 60, first_length)))
    second = app.library.register(*inspect_song(song(tmp_path / "二曲目.mid", 64)))
    return root, app, first, second


@pytest.mark.parametrize(("width", "height", "compact"), [(1300, 685, True), (1790, 970, False)])
def test_transport_and_roll_fit_window(gui, tmp_path, width, height, compact):
    root, app, first, _ = prepare(gui, tmp_path)
    root.geometry(f"{width}x{height}+0+0")
    root.deiconify()
    app.load(app.library.path_for(first))
    pump(root, lambda: app.ready and app.roll.winfo_height() > 90)
    assert app.compact is compact
    assert app.play_button.winfo_viewable() and app.seek_bar.winfo_viewable()
    assert app.roll.winfo_rooty() + app.roll.winfo_height() <= root.winfo_rooty() + root.winfo_height()


def test_playlist_advances_and_finishes_idle(gui, tmp_path):
    root, app, first, second = prepare(gui, tmp_path)
    assert [app.tabs.tab(tab, "text") for tab in app.tabs.tabs()] == [
        "プレーヤー", "楽曲ライブラリ", "編曲・トラック割り当て", "モーター設定・スイープ", "診断・ログ",
        "リアルタイム音声", "AI採譜・編曲", "HDD制御",
    ]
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
    root, app, first, second = prepare(gui, tmp_path, first_length=2000)
    app.loop.set(True)
    app.start_playlist((first, second))
    pump(root, lambda: app.frame.state == "playing")
    # The serial worker reports an error only after taking its safe-stop path.
    app.worker.submit("stop")
    app.worker.emit("error", "模擬切断")
    pump(root, lambda: app.queue_token is None and app.frame.state == "idle")
    assert second not in app.library.data["recent"]


def test_offline_comparison_does_not_issue_worker_jobs(gui, tmp_path, monkeypatch):
    root, app, first, _ = prepare(gui, tmp_path)
    app.load(app.library.path_for(first))
    pump(root, lambda: app.ready)
    commands = []
    original = app.worker.submit
    def record(job, *args):
        commands.append(job)
        return original(job, *args)
    monkeypatch.setattr(app.worker, "submit", record)
    app.compare_configurations()
    pump(root, lambda: bool(app.comparison[-1]))
    assert not commands
    assert [n for n, _, _ in app.comparison[-1]] == [1, 2, 3, 4]


def test_old_profile_import_preserves_source_and_m4_lock(gui, tmp_path, monkeypatch):
    _, app, _, _ = prepare(gui, tmp_path)
    source = tmp_path / "以前のモーター.json"
    first, second, _, _ = default_profiles()
    save_profiles((replace(first, name="既存の旋律"), second), source,
                  settings={"mode": "TRACK", "routes": [{"motor": 1, "track": 2, "channel": None}]})
    original = source.read_bytes()
    monkeypatch.setattr(screen.filedialog, "askopenfilename", lambda **_: str(source))
    app.import_profiles()
    assert source.read_bytes() == original
    assert load_profiles(app.profile_path)[0].name == "既存の旋律"
    assert app.new_song_defaults.mode == "TRACK" and app.route_fields[1][0].get() == "2"
    assert 4 not in app.live_enabled

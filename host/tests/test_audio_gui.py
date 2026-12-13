from dataclasses import replace
from threading import Event
from time import monotonic
from types import SimpleNamespace

from motor_sound.audio_capture import Endpoint
from motor_sound.audio_live import Snapshot
from motor_sound.audio_pitch import Analyzer
from test_audio_pitch import signal
from test_gui import gui


def test_audio_tab_waits_for_explicit_capture_and_preview_never_opens_com(gui, monkeypatch):
    root, new = gui
    com_calls = []
    capture_calls = []

    def forbidden(*args):
        com_calls.append(args)
        raise AssertionError("Preview opened COM")

    app = new(True, connector=forbidden, ports=forbidden)
    root.deiconify()
    app.tabs.select(5)
    panel = app.audio_panel
    assert panel.session is None and not capture_calls

    def mock_capture(index, settings):
        capture_calls.append(index)
        closed = Event()
        start = monotonic()
        audio = signal(48000, settings.window, [(440, .25)])
        analyzer = Analyzer(48000, 1, replace(settings, settle_ms=0))
        analysis = analyzer.feed(audio.tobytes(), start)
        return SimpleNamespace(start=lambda: None, stop=closed.set, closed=closed, error=None,
                               endpoint=Endpoint(0, "Synthetic", 48000, 1), output=None,
                               settings=settings, latest=Snapshot(analysis, start, start, start), dropped=0)

    monkeypatch.setattr(panel, "capture", mock_capture)
    root.update()
    panel.acquire.invoke()
    assert capture_calls == [None], panel.status.get()
    panel.poll()
    assert "A4" in panel.pitch.get(), panel.status.get()
    panel.play_live()
    assert panel.armed and "実機出力なし" in panel.status.get()
    assert panel.motor_labels[3].get() == "M4  無効"
    assert panel.acquire.instate(("disabled",))
    original = panel.session
    app.stop()
    assert original.closed.is_set() and panel.session is None
    assert capture_calls == [None] and not com_calls


def test_mode_change_and_close_end_active_capture(gui):
    root, new = gui
    app = new(True, connector=lambda *_: None, ports=lambda: [])
    calls = []
    for action in (app.change_mode, app.close):
        done = Event()
        app.audio_panel.session = SimpleNamespace(stop=lambda: (calls.append("stop"), done.set()), closed=done)
        action()
        assert done.is_set() and not app.audio_panel.busy
    assert calls == ["stop", "stop"]

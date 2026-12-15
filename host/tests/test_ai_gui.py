from threading import Event
from types import SimpleNamespace

import soundfile as sf

from motor_sound.ai_live import AiFrame
from motor_sound import ai_ui
from test_ai_transcription import audio
from test_gui import gui, pump


def test_offline_wav_and_midi_tab_use_no_serial(gui, tmp_path):
    app = create_preview(gui)
    path = tmp_path / "採譜試験.wav"
    sf.write(path, audio(), 22050)
    app.tabs.select(5)
    app.audio_tabs.select(1)
    app.root.update()
    app.ai_panel.transcribe_file(path)
    pump(app.root, lambda: not app.ai_panel.busy)
    notes, events, _, _ = app.ai_panel.result
    assert {60, 64, 69} <= {note.note for note in notes}
    assert all(event.channel != 4 for event in events)
    assert app.ai_panel.state.get() == "OFFLINE 採譜完了"


def create_preview(gui):
    root, new = gui
    def forbid(*_):
        raise AssertionError("Preview accessed a serial port")
    app = new(True, connector=forbid, ports=forbid)
    root.deiconify()
    return app


def test_preview_mode_changes_and_preserves_audio_error(gui, monkeypatch):
    app = create_preview(gui)
    root = app.root
    app.tabs.select(5)
    app.audio_tabs.select(1)
    root.update()
    def capture(*args):
        closed = Event()
        state = SimpleNamespace(start=lambda: None, stop=closed.set, closed=closed, error=None,
                                latest=AiFrame(3000, 800, (), (), 50., 5.),
                                ring=SimpleNamespace(position_ms=3000), output=None, profiles=args[-1],
                                timeline=SimpleNamespace(base=None), delay=5)
        return state
    monkeypatch.setattr(ai_ui, "AiSession", capture)
    app.ai_panel.start()
    source = app.ai_panel.session
    pump(root, lambda: app.ai_panel.play.instate(("!disabled",)))
    assert not app.ai_panel.armed and app.ai_panel.mode.instate(("disabled",))
    app.worker.emit("realtime", (source, ("error", "模擬推論エラー")))
    pump(root, lambda: source.closed.is_set())
    assert app.ai_panel.state.get() == "模擬推論エラー"
    pump(root, lambda: app.ai_panel.closing_session is None)
    app.ai_panel.start()
    source = app.ai_panel.session
    app.audio_tabs.select(0)
    pump(root, source.closed.is_set)
    assert not app.audio_busy

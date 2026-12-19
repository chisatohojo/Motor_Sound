from threading import Event
from time import monotonic, sleep
import tkinter as tk

import numpy as np
import soundfile as sf

from motor_sound.gui import App
from motor_sound.studio_preview import render
from motor_sound.worker import Worker


def until(root, check, timeout=8):
    end = monotonic() + timeout
    while monotonic() < end:
        root.update()
        if check():
            return
        sleep(.015)
    raise AssertionError("Studio GUI did not reach expected state")


def test_studio_source_analysis_rearranges_without_com_or_playback(tk_display, tmp_path):
    def forbidden(*args):
        raise AssertionError("Studio attempted to access COM")

    root = tk.Toplevel(tk_display)
    app = App(root, preview=True, profile_path=tmp_path / "設定.json", worker=Worker(connector=forbidden, ports=forbidden))
    source = tmp_path / "試験音声.wav"
    t = np.arange(22050) / 22050
    sf.write(source, (.3 * np.sin(2 * np.pi * 440 * t)).astype(np.float32), 22050)
    panel = app.studio_panel
    try:
        app.tabs.select(6)
        panel.set_source(source)
        panel.mode.set("STANDARD")
        panel.model.set("FFT POLY")
        panel.start_analysis()
        until(tk_display, lambda: panel.job is None)
        assert panel.analysis and any(n.note == 69 for n in panel.analysis.corrected)
        assert panel.arrangement.tones and panel.playing is None and not app.connected
        assert 4 not in app.live_enabled
        analysis = panel.analysis
        panel.count.set("10")
        panel.rearrange()
        until(tk_display, lambda: panel.job is None)
        assert panel.analysis is analysis and any(key[0] == 10 for key in panel.arrangements)
        path = tmp_path / "試聴.wav"
        duration = render(path, .2, analysis.duration, "モーター合成音", tones=panel.arrangement.tones)
        pcm, rate = sf.read(path)
        assert rate == 24000 and duration == .8 and np.max(np.abs(pcm)) > .01
    finally:
        app.close()
        until(tk_display, lambda: not root.winfo_exists())


def test_studio_window_close_cancels_recording_thread(tk_display, tmp_path):
    root = tk.Toplevel(tk_display)
    app = App(root, preview=True, profile_path=tmp_path / "profile.json", worker=Worker(ports=lambda: ()))
    finished = Event()

    def fake_capture(cancel):
        assert cancel.wait(5)
        finished.set()
        raise InterruptedError

    app.studio_panel.launch("record", fake_capture)
    assert app.audio_busy
    app.close()
    until(tk_display, lambda: not root.winfo_exists())
    assert finished.is_set()

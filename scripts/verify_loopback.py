"""Play a quiet synthetic chord through Windows and verify default WASAPI capture."""

import io
import json
import sys
import wave
import winsound
from pathlib import Path
from time import monotonic, sleep

import numpy as np

from motor_sound.audio_capture import endpoints
from motor_sound.audio_live import AudioSession
from motor_sound.audio_pitch import PitchSettings, cents


def chord_wave():
    t = np.arange(44100 * 2) / 44100
    data = sum(.045 * np.sin(2 * np.pi * hz * t) for hz in (262, 440, 660))
    result = io.BytesIO()
    with wave.open(result, "wb") as output:
        output.setparams((1, 2, 44100, len(data), "NONE", "not compressed"))
        output.writeframes((data * 32767).astype("<i2").tobytes())
    return result.getvalue()


def verify(path):
    devices, default = endpoints()
    if default is None:
        print("Default WASAPI endpoint unavailable.")
        return 2
    session = AudioSession(None, PitchSettings(mode="POLY", settle_ms=20))
    session.start()
    try:
        deadline = monotonic() + 3
        while session.endpoint is None and not session.error and monotonic() < deadline:
            sleep(.01)
        assert session.endpoint is not None, session.error
        # winsound memory playback is synchronous on its own thread.
        from threading import Thread
        playback = Thread(target=winsound.PlaySound, args=(chord_wave(), winsound.SND_MEMORY), daemon=True)
        playback.start()
        matches = []
        seen = None
        while playback.is_alive() and not session.error:
            snapshot = session.latest
            if snapshot and snapshot is not seen:
                seen = snapshot
                pitches = snapshot.analysis.stable
                if all(any(cents(p.hz, hz) < 10 for p in pitches) for hz in (262, 440, 660)):
                    matches.append({"hz": [round(p.hz, 2) for p in pitches],
                                    "analysis_ms": snapshot.analysis.elapsed_ms,
                                    "callback_ms": (snapshot.arrived - snapshot.captured) * 1000})
            sleep(.01)
        assert matches, session.error or "Synthesized chord was not found on default output."
        report = {"devices": len(devices), "rate": session.endpoint.rate, "channels": session.endpoint.channels,
                  "matching_frames": len(matches), "representative_frame": matches[len(matches) // 2],
                  "dropped": session.dropped}
        path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report))
        return 0
    finally:
        session.stop()
        assert session.closed.wait(3)


if __name__ == "__main__":
    raise SystemExit(verify(Path(sys.argv[1])))

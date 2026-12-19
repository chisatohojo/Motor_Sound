import json
from collections import Counter
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from motor_sound.ai_live import Finalizer
from motor_sound.ai_stream import AiOutput
from motor_sound.arrangement import arrange
from motor_sound.device import DeviceError, Rejected
from motor_sound.midi import read_midi
from motor_sound.music_voices import motor_arrangement
from motor_sound.profiles import default_profiles
from motor_sound.transcription import BasicPitch, PRESETS, RATE
from motor_sound.worker import Worker
from test_ai_stream import profiles, source
from test_ai_transcription import audio
from test_protocol_integration import native_rig


def stress(channels, run, executable=None):
    with native_rig(4, executable=executable) as (wire, device, player):
        profiles = tuple(replace(p, enabled=p.id <= channels, recommended_min_hz=250,
                                 recommended_max_hz=1000) for p in default_profiles())
        song = read_midi(Path("samples/12_four_channel_stress.mid"))
        plan = arrange(song, profiles)
        player.load(plan, song.duration_us, profiles, 100)
        player.play(False)
        sid = player.stream.id
        expected = player.window.events
        assert len(expected) == (2304 if channels == 3 else 3072)
        pattern = (2,) if run == 0 else (1, 3, 2, 1, 2, 4, 2, 1)
        for i in range(10000):
            wire.delay_ms = pattern[i % len(pattern)]
            if player.update().state == "done":
                break
            wire.advance(5 + (i + run) % 3)
        assert player.state == "done"
        assert wire.measure() == (0, 0, len({entry.at_ms for entry in expected}))
        if executable is None:
            counts = Counter(entry.tone.motor for entry in expected)
            assert tuple(map(int, wire.send(b"@COUNTS").split())) == tuple(counts[i] for i in range(1, 5))
        sent = [line for line in wire.traffic if line.startswith("ADD ")]
        assert sent == [f"ADD {sid} {e.at_ms} {e.tone.motor} {e.millihz} {e.duration_ms}" for e in expected]
        assert wire.traffic.count("BEGIN") == 1
        return len(expected)


@pytest.mark.parametrize("channels", (3, 4))
@pytest.mark.parametrize("run", range(10))
def test_stress_midi(channels, run):
    stress(channels, run)


@pytest.mark.parametrize("at,cause", ((60_000, None), (60_001, "LATE"),
                                      (800_000, "HORIZON"), (1_000_000, "TIMEOUT")))
def test_first_fault_survives_rejections_and_stop(at, cause):
    with native_rig(4) as (wire, device, _):
        sid = int(device.command("BEGIN"))
        device.command(f"ADD {sid} 0 1 440000 30")
        device.command(f"ADV {sid} 750")
        device.command(f"START {sid}")
        wire.send(b"@GAP 49999")
        device.command(f"ADD {sid} 750 2 466164 30")
        if at >= 800_000:
            wire.send(b"@GAP 50000")
            wire.send(b"@TICK")
            wire.advance(30)
        wire.send(f"@GAP {at}".encode())
        wire.now_ms = at // 1000
        wire.send(b"@TICK")
        if cause is None:
            assert wire.measure() == (1, 1, 1)
            assert json.loads(device.command("DIAG"))["fault"] is None
            return
        assert wire.measure()[:2] == (0, 0)
        initial = json.loads(device.command("DIAG"))["fault"]
        assert (initial["sid"], initial["cause"], initial["time_us"], initial["horizon_ms"]) == (sid, cause, at, 750)
        if cause == "LATE":
            assert (initial["late_us"], initial["queued"], initial["next_ms"]) == (10001, 2, 0)
        with pytest.raises(Rejected, match="ADV .*ERR SESSION"):
            device.command(f"ADV {sid} 800")
        device.stop()
        device.status()
        assert json.loads(device.command("DIAG"))["fault"] == initial
        assert device.command("BSTAT").endswith(" 128")
        next_sid = int(device.command("BEGIN"))
        assert next_sid != sid
        with pytest.raises(Rejected, match="SESSION"):
            device.command(f"START {sid}")
        device.command(f"ADD {next_sid} 0 1 440000 30")
        device.command(f"END {next_sid} 30")
        device.command(f"START {next_sid}")
        wire.advance(81)
        assert device.status().last_stop == "COMPLETE"
        assert json.loads(device.command("DIAG"))["fault"] == initial


def test_cache_miss_burst_and_queued_stop():
    with native_rig(4) as (wire, device, _):
        sid = int(device.command("BEGIN"))
        for i in range(64):
            device.command(f"ADD {sid} {i * 8} 1 {50000+i*14951} 8")
        device.command(f"ADD {sid} 512 1 {50000+63*14951} 8")
        device.command(f"END {sid} 520")
        device.command(f"START {sid}")
        wire.send(b"@GAP 50001")
        device.stop()
        wire.send(b"@TICK")
        assert wire.measure() == (0, 0, 0)
        diag = json.loads(device.command("DIAG"))
        assert diag["fault"] is None and (diag["cache_misses"], diag["cache_hits"]) == (64, 1)


@pytest.mark.parametrize("injection,cause,error", ((b"@DROP", "USB_LOST", "NONE"),
                                                    (b"@TX_FULL", "REJECTED", "TX_OVERFLOW")))
def test_fault_after_start_clears_active_and_queued_outputs(injection, cause, error):
    with native_rig(4) as (wire, device, _):
        sid = int(device.command("BEGIN"))
        device.command(f"ADD {sid} 0 1 440000 5000")
        device.command(f"ADD {sid} 500 2 466164 30")
        device.command(f"ADV {sid} 750")
        device.command(f"START {sid}")
        wire.advance(50)
        assert wire.measure() == (1, 1, 1)
        wire.send(injection)
        device.stop()
        fault = json.loads(device.command("DIAG"))["fault"]
        assert (fault["sid"], fault["cause"], fault["error"], fault["queued"]) == (sid, cause, error, 1)
        wire.advance(750)
        assert wire.measure() == (0, 0, 1)


def test_worker_stops_before_diagnosing_and_matches_fault_sid():
    with native_rig(4) as (wire, device, player):
        player.load(arrange(read_midi(Path("samples/04_original.mid")), profiles()),
                    2_000_000, profiles(), song_name="diagnostic.mid")
        player.play(False)
        sid = player.stream.id
        device.command(f"ADV {sid} 150")
        device.command(f"START {sid}")
        wire.advance(200)
        with pytest.raises(Rejected) as rejected:
            device.command(f"ADV {sid} 200")
        worker = Worker.__new__(Worker)
        worker.player, worker.realtime = player, None
        logs = []
        worker.log = logs.append
        worker.emit = lambda *_: None
        worker._recover("update", (), rejected.value)
        assert wire.traffic[-2:] == ["STOP", "DIAG"]
        assert any("HORIZON / UNDERRUN" in line for line in logs)
        assert any("diagnostic.mid" in line for line in logs)
        assert any(f"ADV {sid} 200 → ERR SESSION" in line for line in logs)
        assert wire.measure()[:2] == (0, 0)


@pytest.mark.parametrize("mode", PRESETS)
def test_ai_presets_through_native_session(mode):
    delay, context, right = PRESETS[mode]
    pcm = np.tile(np.r_[audio(), np.zeros(RATE, np.float32)], 4)
    engine = BasicPitch()
    with native_rig(4) as (wire, device, player):
        capture = source(device.clock, delay)
        output = AiOutput(device, capture, profiles(), player.caps, clock=device.clock)
        finalizer = Finalizer(capture.timeline)
        analyzed = 0
        for _ in range(350):
            while analyzed + 600 <= wire.now_ms:
                analyzed += 600
                begin = max(0, analyzed - round(context * 1000))
                end = round(analyzed * RATE / 1000)
                data = pcm[round(begin * RATE / 1000):end]
                if not len(data):
                    data = np.zeros(round(context * RATE), np.float32)
                result = engine.transcribe(data, mode)
                _, plan = motor_arrangement(result.notes, result.duration, profiles(), mode)
                finalizer.update(begin, max(0, analyzed - round(right * 1000)), plan, result.duration)
            output.update()
            wire.advance(50)
        assert output.started and output.status.state == "running"
        assert wire.traffic.count("BEGIN") == wire.traffic.count(f"START {output.id}") == 1
        assert wire.measure()[2] > 0
        assert list(map(int, wire.send(b"@COUNTS").split()))[3] == 0
        capture.error = "WASAPI synthetic gap"
        with pytest.raises(DeviceError, match="WASAPI"):
            output.update()
        device.stop()
        assert wire.measure()[:2] == (0, 0)

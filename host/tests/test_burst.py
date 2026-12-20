import csv
from dataclasses import replace
from time import monotonic

import numpy as np
import pytest

from motor_sound.device import DeviceError, Rejected
from motor_sound.vcm import BridgeSession, BridgeStatus, Burst
from motor_sound.vcm_preview import NOTES, burst_levels, electrical, reference_pcm
from test_gui import gui, pump
from test_protocol_integration import native_rig


@pytest.mark.parametrize("hz", [250, 440, 500, 880, 1000])
@pytest.mark.parametrize("duty", [10, 11, 20, 50])
def test_full_burst_and_native_status(hz, duty):
    plan = Burst(hz, duty, 2)
    levels = burst_levels(plan)
    halves = levels.reshape(-1, plan.half_ticks)
    assert len(halves) == 4 and np.all(halves[::2] == -halves[1::2])
    assert not halves[:, -100:].any()
    assert np.count_nonzero(levels) == 2 * plan.on_us
    assert np.count_nonzero(levels == 1) == np.count_nonzero(levels == -1)
    assert abs(plan.frequency - hz) <= .5
    assert reference_pcm([plan]).size == round(48000 * plan.duration_us / 1e6)
    with native_rig(4) as (wire, device, _):
        wire.advance(1000)
        s = BridgeSession(device, lambda *_: None, lambda *_: None)
        assert s.probe() and s.tone_capable
        s.operate("h1_arm", s.identity)
        key = s.status.key
        s.operate("h1_tone", s.identity, key, hz, duty, plan.cycles)
        assert s.status.state == "waking" and s.status.burst == plan
        wire.advance(2)
        s.refresh()
        assert s.status.state == "burst"
        wire.advance((plan.duration_us + 999) // 1000)
        s.refresh()
        assert not s.active and s.status.reason == "COMPLETE" and s.status.cooldown == 1000
        assert wire.send(b"@H1") == b"0 1"
        with pytest.raises(Rejected, match="SESSION"):
            device.command(f"VTONE {key} 440 20 2")


@pytest.mark.parametrize("args", [(249, 20, 2), (1001, 20, 1), (440, 9, 1), (440, 51, 1),
                                  (440, 20, 0), (440, 20, 9), (250, 10, 6), (250, 50, 3),
                                  (440, True, 1), (440, 20, 2**32 + 1)])
def test_invalid_burst(args):
    with pytest.raises(ValueError):
        Burst(*args)


def test_limits_and_quantization():
    assert Burst(250, 10, 5).duration_us == 20000
    assert Burst(380, 40, 5).on_us == 5000
    with pytest.raises(ValueError):
        Burst(380, 41, 5)
    for hz in range(250, 1001):
        b = Burst(hz, 10, 1)
        assert abs(b.frequency - hz) <= .5
        assert 100 <= b.half_ticks - b.carriers * 100 < 200
    with pytest.raises(DeviceError):
        BridgeStatus.parse("1 burst 0 1 0 NONE 440 20 2 1123", True)
    assert electrical()[3:] == (10.693, 34.305)
    with pytest.raises(ValueError):
        electrical(float("nan"))


@pytest.mark.parametrize("version", ["0.4.0", "0.5.0"])
def test_pulse_only_caps_never_issue_vtone(version):
    with native_rig(4) as (wire, device, _):
        device.version = replace(device.version, firmware=version)
        command = device.command
        def legacy(line):
            if line == "VCAPS":
                return "1 H1 PULSE 5 1000 2000"
            reply = command(line)
            return " ".join(reply.split()[:6]) if line == "VSTATUS" else reply
        device.command = legacy
        wire.advance(1000)
        s = BridgeSession(device, lambda *_: None, lambda *_: None)
        assert s.probe() and not s.tone_capable
        s.operate("h1_arm", s.identity)
        with pytest.raises(DeviceError):
            s.operate("h1_tone", s.identity, s.status.key, 440, 20, 2)
        s.operate("h1_pulse", s.identity, s.status.key, 0, 1)
        wire.advance(3)
        assert wire.send(b"@H1") == b"0 1"
        assert not any(line.startswith("VTONE") for line in wire.traffic)


def test_notes_and_preview_are_silent(gui):
    root, new = gui
    unexpected = []
    app = new(True, connector=lambda *a: unexpected.append(a), ports=lambda: unexpected.append("ports"))
    p = app.hdd
    app.tabs.select(7)
    assert p.plan == Burst()
    for name, hz in NOTES.items():
        p.note.set(name)
        p.notes.event_generate("<<ComboboxSelected>>")
        assert p.plan.hz == hz
        p.action("h1_tone")
    pump(root, lambda: app.worker.preview)
    assert not unexpected and not app.worker.bridge
    p.tone_hz.set("250")
    p.cycles.set("6")
    assert not p.plan and not p.segments


@pytest.mark.parametrize("interrupt", [False, True])
def test_gui_native_one_shot_record(gui, tmp_path, monkeypatch, interrupt):
    root, new = gui
    with native_rig(4) as (wire, device, _):
        wire.advance(1000)
        close = wire.close
        wire.close = lambda: None
        device.clock = monotonic
        wire.delay_ms = 2
        app = new(False, connector=lambda *_: device, ports=lambda: ())
        p = app.hdd
        try:
            app.connect("MOCK")
            pump(root, lambda: p.identity and p.status.tone_capable)
            p.action("h1_arm")
            pump(root, lambda: p.status.state == "armed")
            p.tone_hz.set("250")
            p.tone_duty.set("50")
            p.cycles.set("3")
            p.action("h1_tone")
            assert not any(line.startswith("VTONE") for line in wire.traffic)
            p.cycles.set("2")
            assert not app.worker.submit("play")
            if interrupt:
                # Freeze the simulated Pico clock once the real state machine reports burst.
                command = device.command
                def freeze(line):
                    response = command(line)
                    if line == "VSTATUS" and " burst " in response:
                        wire.delay_ms = 0
                    return response
                device.command = freeze
            p.action("h1_tone")
            p.action("h1_tone")
            if interrupt:
                pump(root, lambda: p.status.state == "burst")
                app.close()
                assert app.worker.closed.wait(2)
                assert wire.traffic[-1] == "STOP" and wire.send(b"@H1") == b"0 1"
                wire.advance(1200)
                assert wire.send(b"@H1") == b"0 1" and p.record is None
                return
            pump(root, lambda: p.record is not None)
            assert p.status.cooldown and p.buttons["h1_tone"].instate(["disabled"])
            commands = [line for line in wire.traffic if line.startswith("VTONE")]
            assert len(commands) == 1 and commands[0].endswith(" 250 50 2")
            target = tmp_path / "評価.csv"
            monkeypatch.setattr("motor_sound.vcm_ui.filedialog.asksaveasfilename", lambda **kw: str(target))
            p.rating.set("音が聞こえる")
            p.memo.set("テスト,1")
            p.tone_hz.set("990")
            p.circuit_inputs[1].set("150")
            p.save()
            with target.open(encoding="utf-8-sig") as stream:
                row, = csv.DictReader(stream)
            assert row["source"] == "H1 COMPLETE" and row["requested_hz"] == "250"
            assert row["duty_percent"] == "50" and row["cycles"] == "2"
            assert row["command_on_us"] == "3900" and float(row["series_ohm"]) == 300
            assert row["rating"] == "音が聞こえる" and row["memo"] == "テスト,1"
            assert 4 not in app.live_enabled
        finally:
            app.close()
            assert app.worker.closed.wait(2)
            wire.close = close
        assert wire.traffic[-1] == "STOP" and wire.send(b"@H1") == b"0 1"

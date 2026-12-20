import csv
from dataclasses import replace
from time import monotonic

import numpy as np
import pytest

from motor_sound.device import DeviceError, Rejected
from motor_sound.vcm import BridgeSession, BridgeStatus
from motor_sound.vcm_preview import MODES, GAP_US, reference_pcm, save_evaluation, sequence
from test_gui import gui, pump
from test_protocol_integration import native_rig


@pytest.mark.parametrize("mode", MODES)
def test_preview_balance_cycle_dead_time_and_audio(mode, tmp_path):
    parts = sequence(mode, 73.42, 880, 38)
    for part in parts:
        half = part.half_us
        cycle = part.level(np.arange(2 * half))
        assert np.array_equal(cycle[:half], -cycle[half:])
        assert cycle.sum() == 0 and np.max(cycle) == 1
        assert not cycle[half - GAP_US:half].any() and not cycle[-GAP_US:].any()
        assert abs(2 * half - 1e6 / part.hz) <= 1
        assert not part.level([part.cycles * 2 * half])[0]
        if part.cycles > 1:
            assert np.array_equal(cycle, part.level(np.arange(2 * half, 4 * half)))
    assert np.max(np.abs(reference_pcm(parts))) > 0
    target = tmp_path / "評価.csv"
    save_evaluation(target, mode, parts, "普通", "短い,合成音")
    with target.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == len(parts)
    assert all(row["source"] == "PC preview" and row["memo"] == "短い,合成音" for row in rows)


@pytest.mark.parametrize("bad", ["", "0 armed 0 1 0 NONE", "42 armed 3 1 0 NONE", "42 invalid 1 5 0 NONE",
                                 "1 idle 0 10 0 NONE", "2 idle 1 1 -1 NONE"])
def test_invalid_status(bad):
    with pytest.raises(DeviceError):
        BridgeStatus.parse(bad)


def test_midi_lockout_and_old_token_after_reconnect():
    with native_rig(4) as (wire, device, player):
        wire.advance(1000)
        bridge = BridgeSession(device, lambda *_: None, lambda *_: None)
        assert bridge.probe() and player.caps.channels == 4
        identity = bridge.identity
        bridge.operate("h1_arm", identity)
        key = bridge.status.key
        with pytest.raises(Rejected, match="BUSY"):
            device.command("BEGIN")
        bridge.refresh()
        assert not bridge.active
        bridge.operate("h1_arm", identity)
        with pytest.raises(Rejected, match="SESSION"):
            device.command(f"VPULSE {key} 0 1")
        assert wire.send(b"@H1") == b"0 0"
        wire.send(b"@DROP")
        assert bridge.probe()
        assert bridge.status.state == "idle"
        with pytest.raises(DeviceError):
            bridge.operate("h1_arm", object())


@pytest.mark.parametrize("version", ("0.2.0", "0.3.0", "0.3.1"))
def test_old_firmware_no_probe(version):
    with native_rig(2 if version == "0.2.0" else 4) as (wire, device, player):
        device.version = replace(device.version, firmware=version)
        assert not BridgeSession(device, lambda *_: None, lambda *_: None).probe()
        assert not any(line.startswith("V") and line != "VERSION" for line in wire.traffic)
        device.freq(1, 440, 100)
        wire.advance(22)
        assert wire.measure()[1] == 1
        device.stop()


def test_native_expiry_during_wake_and_malformed_frame():
    with native_rig(4) as (wire, device, _):
        wire.advance(1000)
        key = device.command("VSTATUS").split()[0]
        token = device.command(f"VARM {key}")
        wire.advance(999)
        device.command(f"VPULSE {token} 1 5")
        wire.advance(2)
        assert wire.send(b"@H1") == b"0 0"
        assert "TIMEOUT" in device.command("VSTATUS")
        key = device.command("VSTATUS").split()[0]
        device.command(f"VARM {key}")
        assert wire.send(b"x" * 97) == b"ERR LINE"
        assert "idle" in device.command("VSTATUS")


def test_preview_tab_uses_no_serial_and_no_real_pulses(gui):
    root, new = gui
    unexpected = []
    app = new(True, connector=lambda *a: unexpected.append(a), ports=lambda: unexpected.append("ports"))
    app.tabs.select(7)
    panel = app.hdd
    for mode in MODES:
        panel.mode.set(mode)
        panel.update()
        assert panel.segments
        for name in ("h1_arm", "forward", "reverse"):
            assert panel.buttons[name].instate(["disabled"])
            panel.action(name)
    app.stop()
    pump(root, lambda: app.worker.preview)
    assert not unexpected and 4 not in app.live_enabled


@pytest.mark.parametrize("close_armed", [False, True])
def test_gui_single_shot_repeat_stop_and_close(gui, close_armed):
    root, new = gui
    with native_rig(4) as (wire, device, _):
        wire.advance(1000)
        # Give the worker sole ownership of simulator traffic until it closes.
        close = wire.close
        wire.close = lambda: None
        device.clock = monotonic
        wire.delay_ms = 2
        app = new(False, connector=lambda *_: device, ports=lambda: ())
        panel = app.hdd
        try:
            app.connect("MOCK")
            pump(root, lambda: panel.identity and not panel.buttons["h1_arm"].instate(["disabled"]))
            panel.action("h1_arm")
            pump(root, lambda: panel.status.state == "armed")
            assert not app.worker.submit("play")
            assert not app.worker.submit("audition", None)
            if close_armed:
                app.close()
                assert app.worker.closed.wait(2)
                assert wire.traffic[-1] == "STOP" and wire.send(b"@H1") == b"0 0"
                assert b" idle " in wire.send(b"VSTATUS")
                return
            panel.action("reverse")
            panel.action("reverse")
            panel.action("forward")
            pump(root, lambda: panel.status.reason == "COMPLETE")
            assert panel.status.cooldown and panel.buttons["h1_arm"].instate(["disabled"])
            assert len([line for line in wire.traffic if line.startswith("VPULSE ")]) == 1
            assert 4 not in app.live_enabled
            app.stop()
            pump(root, lambda: panel.status.reason == "STOP")
        finally:
            app.close()
            assert app.worker.closed.wait(2)
            wire.close = close
        assert wire.traffic[-1] == "STOP" and wire.send(b"@H1") == b"0 1"

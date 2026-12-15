from contextlib import contextmanager
from dataclasses import replace
from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace

import pytest

from motor_sound.audio_capture import AudioBlock, Endpoint
from motor_sound.audio_live import AudioSession, RealtimeOutput, Snapshot, assign
from motor_sound.audio_pitch import Pitch, PitchSettings
from motor_sound.device import DeviceError, NoCommunication, Status
from motor_sound.player import Capability
from motor_sound.profiles import default_profiles
from motor_sound.worker import Worker
from test_audio_pitch import signal
from test_player import BufferedDevice, Time


def wait_for(condition):
    deadline = monotonic() + 3
    while not condition():
        assert monotonic() < deadline
        sleep(.005)


def pitches(*frequencies):
    return tuple(Pitch(hz, .95, 1) for hz in frequencies)


def source(settings=None):
    cancel = Event()
    return SimpleNamespace(error=None, cancelled=cancel, stop=cancel.set, closed=Event(), latest=None,
                           settings=settings or PitchSettings(mode="POLY", voices=4))


def frame(input_source, time, *frequencies):
    input_source.latest = Snapshot(SimpleNamespace(stable=pitches(*frequencies)), time, time, time)


class LiveDevice(BufferedDevice):
    def __init__(self, clock):
        super().__init__(clock, Capability(channels=4))
        self.version.firmware = "0.3.0"
        self.lost = False
        self.failure = None

    def freq(self, channel, hz, ms):
        if self.checkpoint:
            self.checkpoint()
        if self.lost:
            raise NoCommunication("模擬 USB 切断")
        self.commands.append((channel, hz, ms))

    def status(self):
        if self.failure:
            return Status(150000000, *self.failure, ())
        return super().status()

    def heartbeat_if_due(self):
        if self.lost:
            raise NoCommunication("模擬 USB 切断")
        super().heartbeat_if_due()


@pytest.mark.parametrize("count", [1, 2, 3, 4])
def test_assign_uses_only_enabled_channels(count):
    profiles = tuple(replace(p, enabled=p.id <= count) for p in default_profiles())
    result = assign(pitches(262, 330, 440, 523, 630), profiles, PitchSettings(mode="POLY", voices=4))
    assert {voice.channel for voice in result} == set(range(1, count + 1))


def test_assignment_obeys_profile_constraints_and_raw_frequency():
    profile = replace(default_profiles()[0], enabled=True, recommended_min_hz=260, recommended_max_hz=600,
                      min_note=60, max_note=78, pitch_factor=1.01, avoid_hz=((439, 450),))
    settings = PitchSettings(mode="SPECTRUM", quantize=False)
    assert not assign(pitches(439), (profile,), settings)
    voice, = assign(pitches(431), (profile,), settings)
    assert voice.frequency == pytest.approx(431 * 1.01)


def test_realtime_sends_no_restarts_for_sustain_and_selective_release():
    clock, input_source = Time(), source()
    board = LiveDevice(clock)
    profiles = tuple(replace(p, enabled=p.id <= 2, max_ms=200) for p in default_profiles())
    output = RealtimeOutput(board, input_source, profiles, clock=clock)
    for i in range(1, 18):
        clock.now = i * .02
        frame(input_source, clock.now, 440, 660)
        output.update()
    command = [item for item in board.commands if isinstance(item, tuple)]
    assert len(command) == 2 and all(item[2] == 200 for item in command)
    assert not input_source.output[0]
    clock.now += .02
    frame(input_source, clock.now, 660)
    output.update()
    assert board.commands[-1] == "DIR 1 0"
    clock.now += .02
    frame(input_source, clock.now)
    output.update()
    assert board.commands[-1] == "DIR 2 0"


def test_pitch_change_uses_remaining_continuous_budget_and_late_result_fails_closed():
    clock, input_source = Time(), source()
    board = LiveDevice(clock)
    profile = replace(default_profiles()[0], enabled=True, max_ms=250)
    output = RealtimeOutput(board, input_source, (profile,), clock=clock)
    for time, hz in ((.02, 440), (.10, 550), (.17, 520)):
        clock.now = time
        frame(input_source, time, hz)
        output.update()
    frequencies = [item for item in board.commands if isinstance(item, tuple)]
    assert 90 <= frequencies[-1][2] <= 100
    clock.now = .37
    with pytest.raises(DeviceError, match="新しい解析"):
        output.update()


@pytest.mark.parametrize("scenario", ["stop", "mode", "usb", "device", "buffer", "heartbeat", "close"])
def test_worker_stops_and_drops_late_audio(scenario):
    board = LiveDevice(monotonic)
    worker = Worker(connector=lambda *_: board, ports=lambda: [])
    input_source = source()
    try:
        worker.submit("connect", "MOCK")
        wait_for(lambda: "CAPS" in board.commands)
        profile = replace(default_profiles()[0], enabled=True)
        worker.submit("realtime_start", input_source, (profile,))
        wait_for(lambda: worker.realtime is not None)
        wait_for(lambda: monotonic() > worker.realtime.armed_at)
        frame(input_source, monotonic(), 440)
        wait_for(lambda: any(isinstance(item, tuple) for item in board.commands))
        worker.submit("play")
        assert not any(str(item).startswith("BEGIN") for item in board.commands)
        if scenario == "usb":
            board.lost = True
        elif scenario == "device":
            input_source.error = "模擬オーディオ切断"
        elif scenario in ("buffer", "heartbeat"):
            board.failure = ("BUFFER", "UNDERRUN") if scenario == "buffer" else ("TIMEOUT", "NONE")
        elif scenario == "mode":
            worker.submit("mode", True)
        else:
            worker.submit(scenario)
        deadline = monotonic() + 2
        while not input_source.cancelled.is_set():
            frame(input_source, monotonic(), 440)
            assert monotonic() < deadline
            sleep(.005)
        frame(input_source, monotonic(), 550)
        slewed = len([item for item in board.commands if isinstance(item, tuple)])
        sleep(.04)
        assert slewed == len([item for item in board.commands if isinstance(item, tuple)]) == 1
        assert "STOP" in board.commands[board.commands.index(next(i for i in board.commands if isinstance(i, tuple))) + 1:]
    finally:
        worker.submit("close")
        assert worker.closed.wait(2)


def test_initial_status_error_is_historical_and_a_new_error_stops():
    board = LiveDevice(monotonic)
    board.failure = ("STOP", "RANGE")
    worker = Worker(connector=lambda *_: board, ports=lambda: [])
    input_source = source()
    try:
        worker.submit("connect", "MOCK")
        wait_for(lambda: "CAPS" in board.commands)
        profile = replace(default_profiles()[0], enabled=True)
        worker.submit("realtime_start", input_source, (profile,))
        wait_for(lambda: worker.realtime is not None)
        wait_for(lambda: monotonic() > worker.realtime.armed_at)
        for _ in range(75):
            frame(input_source, monotonic(), 440)
            assert not input_source.cancelled.is_set()
            sleep(.01)
        assert any(isinstance(command, tuple) for command in board.commands)
        board.failure = ("STOP", "TX_OVERFLOW")
        deadline = monotonic() + 1
        while not input_source.cancelled.is_set():
            assert monotonic() < deadline
            frame(input_source, monotonic(), 440)
            sleep(.01)
        wait_for(lambda: board.commands.count("STOP") >= 2)
        with worker.messages.mutex:
            messages = list(worker.messages.queue)
        assert any(kind == "realtime" and isinstance(data[1], tuple)
                   and data[1][0] == "error" and "TX_OVERFLOW" in data[1][1] for kind, data in messages)
    finally:
        worker.submit("close")
        assert worker.closed.wait(2)


@pytest.mark.parametrize("event", ["disconnect", "stale", "stop"])
def test_capture_thread_cancels_cleanly(event):
    running = Event()
    running.set()
    release = Event()
    endpoint = Endpoint(5, "Synthetic", 48000, 1)

    @contextmanager
    def capture(index, hop_ms, receive):
        assert index == 5 and hop_ms == 20
        pcm = signal(48000, 4096, [(440, .25)]).tobytes()
        now = monotonic()
        receive(AudioBlock(1, pcm, now - (1 if event == "stale" else 0), now))
        try:
            yield endpoint, running.is_set
        finally:
            release.set()

    session = AudioSession(5, PitchSettings(settle_ms=0), capture=capture)
    session.start()
    if event != "stale":
        wait_for(lambda: session.latest is not None)
        if event == "disconnect":
            running.clear()
        else:
            session.stop()
    assert session.closed.wait(2) and release.is_set()
    assert bool(session.error) is (event != "stop")
    assert session.latest is None

import json
import math
import time
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Callable

import serial
from serial.tools import list_ports

VID_PID = (0x2E8A, 0x0009)
MAX_LINE = 96
MAX_REPLY = 1536
REPLY_TIMEOUT = 0.45
Logger = Callable[[str, str], None]
DIAG_FIRMWARE = ("0.3.1", "0.4.0", "0.5.0")
REALTIME_FIRMWARE = ("0.3.0", *DIAG_FIRMWARE)


class DeviceError(Exception):
    """Device selection, transport, or protocol failure."""


class Rejected(DeviceError):
    """A well-framed command rejection reported by the firmware."""

    def __init__(self, message, *, command=None):
        super().__init__(message)
        self.command = command


class NoCommunication(DeviceError):
    """The serial transport stopped responding."""


def decimal_hz(value: float) -> str:
    if not math.isfinite(value) or value <= 0:
        raise ValueError("周波数には正の有限値を指定してください。")
    result = f"{value:.12f}".rstrip("0").rstrip(".")
    if result == "0":
        raise ValueError("周波数が小さすぎます。")
    return result


@dataclass(frozen=True)
class Version:
    firmware: str
    protocol: int
    heartbeat_ms: int
    timeout_ms: int


@dataclass(frozen=True)
class Channel:
    channel: int
    state: str
    direction: int
    duration_ms: int
    requested_hz: float
    actual_hz: float
    error_hz: float
    div16: int
    top: int


@dataclass(frozen=True)
class Status:
    clock_hz: int
    last_stop: str
    last_error: str
    channels: tuple[Channel, ...]

    def channel(self, number: int) -> Channel:
        return self.channels[number - 1]


def parse_status(payload: str) -> Status:
    try:
        value = json.loads(payload)
        if not isinstance(value, dict):
            raise ValueError
        channels = tuple(Channel(**entry) for entry in value["channels"])
        if not channels:
            raise ValueError
        if type(value["clock_hz"]) is not int or value["clock_hz"] <= 0:
            raise ValueError
        if not all(isinstance(value[key], str) for key in ("last_stop", "last_error")):
            raise ValueError
        for number, channel in enumerate(channels, 1):
            if (
                type(channel.channel) is not int or channel.channel != number
                or channel.state not in ("idle", "pending", "playing")
                or type(channel.direction) is not int or channel.direction not in (0, 1)
                or any(type(field) is not int or field < 0 for field in (
                    channel.duration_ms, channel.div16, channel.top
                ))
                or any(type(field) not in (int, float) or not math.isfinite(field) for field in (
                    channel.requested_hz, channel.actual_hz, channel.error_hz
                ))
            ):
                raise ValueError
        return Status(value["clock_hz"], value["last_stop"], value["last_error"], channels)
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise DeviceError("STATUS の応答形式が不正です。") from exc


class Device:
    def __init__(
        self, wire, log: Logger | None = None, *,
        clock=time.monotonic, sleep=time.sleep,
    ):
        self.wire = wire
        self.log = log
        self.clock = clock
        self.sleep = sleep
        self.version: Version | None = None
        self.next_heartbeat = 0.0
        self.synced = True
        self.checkpoint = None
        self.trace = deque(maxlen=64)
        self.trace_epoch = clock()
        self.heartbeat_at = None

    def _write(self, data: bytes) -> None:
        if self.log:
            self.log("TX", data.decode("ascii").rstrip("\n"))
        if self.wire.write(data) != len(data):
            raise DeviceError("送信が途中で停止しました。")

    def _request(self, command: str, expected: str, *, reply_timeout=REPLY_TIMEOUT,
                 interruptible=True) -> str:
        if interruptible and self.checkpoint:
            self.checkpoint()
        if not self.synced:
            raise DeviceError("通信が中断されました。")
        data = command.encode("ascii")
        if len(data) > MAX_LINE or any(byte < 32 or byte > 126 for byte in data):
            raise ValueError("コマンド形式が不正です。")
        sent = self.clock()
        line = "応答なし"
        interval = (sent - self.heartbeat_at) * 1000 if command == "HEARTBEAT" and self.heartbeat_at is not None else None
        if command == "HEARTBEAT":
            self.heartbeat_at = sent
        try:
            self._write(data + b"\n")
            end = self.clock() + reply_timeout
            response = bytearray()
            while self.clock() < end:
                chunk = self.wire.read(1)
                if not chunk:
                    continue
                if chunk == b"\n":
                    break
                response.extend(chunk)
                if len(response) >= MAX_REPLY:
                    raise DeviceError("応答が長すぎます。")
            else:
                raise NoCommunication(f"{command.split()[0]} の応答がありません。")
            line = response.decode("ascii").removesuffix("\r")
            if self.log:
                self.log("RX", line)
            if line.startswith("ERR ") and len(line.split()) == 2:
                raise Rejected(f"{command} → {line}", command=command)
            prefix = f"OK {expected}"
            if line == prefix:
                return ""
            if line.startswith(prefix + " "):
                return line[len(prefix) + 1:]
            raise DeviceError(f"{command.split()[0]} への予期しない応答 {line!r}")
        except Rejected:
            raise
        except (serial.SerialException, OSError) as exc:
            self.synced = False
            raise NoCommunication(f"シリアル通信エラー ({exc})") from exc
        except UnicodeError as exc:
            self.synced = False
            raise DeviceError("ASCII でない応答を受信しました。") from exc
        except (DeviceError, KeyboardInterrupt):
            self.synced = False
            raise
        finally:
            gap = f" HB間隔={interval:.1f}ms" if interval is not None else ""
            self.trace.append(f"+{(sent - self.trace_epoch) * 1000:.1f}ms {command} → {line[:240]} "
                              f"RTT={(self.clock() - sent) * 1000:.1f}ms{gap}")

    def identify(self) -> Version:
        if self._request("PING", "PONG") != "Motor_Sound 1":
            raise DeviceError("Motor_Sound プロトコル v1 の機器を識別できませんでした。")
        try:
            firmware, protocol, heartbeat, timeout = self._request("VERSION", "VERSION").split()
            version = Version(firmware, int(protocol), int(heartbeat), int(timeout))
            if version.protocol != 1 or not 0 < version.heartbeat_ms < version.timeout_ms:
                raise ValueError
        except ValueError as exc:
            raise DeviceError("VERSION の応答形式またはプロトコルが不正です。") from exc
        self.version = version
        return version

    def command(self, line: str) -> str:
        if self.version is None:
            raise DeviceError("演奏・操作の前に機器を識別してください。")
        expected = line.split()[0]
        return self._request(line, expected)

    def status(self) -> Status:
        return parse_status(self.command("STATUS"))

    def heartbeat(self) -> None:
        sent_at = self.clock()
        self.command("HEARTBEAT")
        assert self.version is not None
        self.next_heartbeat = sent_at + self.version.heartbeat_ms / 1000

    def heartbeat_if_due(self) -> None:
        if self.clock() >= self.next_heartbeat:
            self.heartbeat()

    def freq(self, channel: int, hz: float, ms: int) -> None:
        self.heartbeat_if_due()
        self.command(f"FREQ {channel} {decimal_hz(hz)} {ms}")

    def note(self, channel: int, note: int, ms: int) -> None:
        self.heartbeat_if_due()
        self.command(f"NOTE {channel} {note} {ms}")

    def sync(self, first_hz: float, second_hz: float, ms: int) -> None:
        self.heartbeat_if_due()
        self.command(f"SYNC {decimal_hz(first_hz)} {decimal_hz(second_hz)} {ms}")

    def direction(self, channel: int, value: int) -> None:
        self.command(f"DIR {channel} {value}")

    def stop(self) -> None:
        if self.version is None:
            raise DeviceError("STOP の前に機器を識別してください。")
        if self.synced:
            self._request("STOP", "STOP", interruptible=False)
        else:
            # End a potentially partial frame, then issue STOP without matching a stale reply.
            self._write(b"\nSTOP\n")

    def wait(self, seconds: float, *, heartbeat=True) -> None:
        end = self.clock() + seconds
        while self.clock() < end:
            if self.checkpoint:
                self.checkpoint()
            if heartbeat:
                self.heartbeat_if_due()
            delay = end - self.clock()
            if heartbeat:
                delay = min(delay, self.next_heartbeat - self.clock())
            if delay > 0:
                self.sleep(min(delay, 0.04) if self.checkpoint else delay)

    def wait_idle(self, channels: tuple[int, ...], ms: int) -> Status:
        end = self.clock() + ms / 1000 + 0.75
        while True:
            self.heartbeat_if_due()
            status = self.status()
            if all(status.channel(ch).state == "idle" for ch in channels):
                if status.last_stop != "COMPLETE":
                    raise DeviceError(f"発音が中断されました ({status.last_stop})。")
                return status
            if self.clock() >= end:
                raise DeviceError("指定時間内に発音が終了しませんでした。")
            self.wait(0.05)


def _open(port: str, factory):
    try:
        return factory(port, baudrate=115200, timeout=0.025, write_timeout=0.15)
    except (serial.SerialException, OSError) as exc:
        raise DeviceError(f"{port} を開けません ({exc})。") from exc


def connect(
    port: str | None = None, log: Logger | None = None, *,
    factory=serial.Serial, list_comports=list_ports.comports,
) -> Device:
    if port:
        candidates = [port]
    else:
        candidates = [item.device for item in list_comports() if (item.vid, item.pid) == VID_PID]
    if not candidates:
        raise DeviceError("Pico 2 の候補が見つかりません。ports または --port を使用してください。")
    found = []
    last_error = None
    try:
        for name in candidates:
            try:
                wire = _open(name, factory)
                device = Device(wire, log)
                try:
                    device.identify()
                except (DeviceError, KeyboardInterrupt):
                    wire.close()
                    raise
                found.append(device)
            except DeviceError as exc:
                last_error = exc
        if len(found) == 1:
            return found.pop()
        if found:
            raise DeviceError("Motor_Sound が複数見つかりました。--port で選択してください。")
        raise DeviceError(f"Motor_Sound を識別できませんでした ({last_error})。")
    finally:
        for device in found:
            device.wire.close()


@contextmanager
def session(port=None, log=None, *, connector=connect):
    device = connector(port, log)
    try:
        yield device
    finally:
        try:
            device.stop()
        except (DeviceError, OSError, KeyboardInterrupt) as exc:
            if log:
                log("LOCAL", f"終了時 STOP 送信/応答エラー ({exc})")
        finally:
            device.wire.close()

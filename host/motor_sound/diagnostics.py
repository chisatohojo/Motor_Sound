import csv
from datetime import datetime
from pathlib import Path

from .device import Device, DeviceError, NoCommunication, Status

SWEEP_HZ = (50, 65, 82, 100, 131, 165, 196, 220, 262, 330, 392, 440, 523, 659, 784, 880, 1000)
RATINGS = ("正常発音", "音量不足", "ガタつき", "共振", "脱調の疑い", "発音不可", "未評価")
SCALE = (60, 62, 64, 65, 67, 69, 71, 72)
TEST_IDS = tuple(f"T{number:02}" for number in range(1, 13))
EXPANSION_TEST_IDS = ("T13", "T14", "T15", "T16")
SWEEP_FIELDS = (
    "timestamp", "channel", "requested_hz", "actual_hz", "error_hz",
    "duration_ms", "direction", "rating", "notes",
)


def semitones(start: int, end: int) -> tuple[float, ...]:
    if not 0 <= start <= end <= 127:
        raise ValueError("MIDI 範囲は 0 ≤ 開始 ≤ 終了 ≤ 127 で指定してください。")
    return tuple(440.0 * 2 ** ((note - 69) / 12) for note in range(start, end + 1))


def sweep(
    device: Device, output: Path, channel: int, frequencies, duration_ms: int, rest_ms: int,
    direction: int | None = None, review=None, *, progress=None,
) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=SWEEP_FIELDS)
        writer.writeheader()
        stream.flush()
        if direction is not None:
            device.direction(channel, direction)
        for index, frequency in enumerate(frequencies):
            if index:
                if progress:
                    progress("rest", index + 1, frequency)
                device.wait(rest_ms / 1000)
            if progress:
                progress("playing", index + 1, frequency)
            timestamp = datetime.now().astimezone().isoformat(timespec="milliseconds")
            device.freq(channel, frequency, duration_ms)
            result = device.wait_idle((channel,), duration_ms).channel(channel)
            try:
                if review:
                    rating, notes = review(result)
                else:
                    rating, notes = RATINGS[-1], ""
            except (KeyboardInterrupt, EOFError, InterruptedError, DeviceError):
                writer.writerow(sweep_row(timestamp, result, RATINGS[-1], ""))
                stream.flush()
                raise
            writer.writerow(sweep_row(timestamp, result, rating, notes))
            stream.flush()


def sweep_row(timestamp, result, rating, notes):
    return {
        "timestamp": timestamp, "channel": result.channel, "requested_hz": result.requested_hz,
        "actual_hz": result.actual_hz, "error_hz": result.error_hz,
        "duration_ms": result.duration_ms, "direction": result.direction,
        "rating": rating, "notes": notes,
    }


def require_idle(status: Status, reason: str | None = None) -> None:
    if any(ch.state != "idle" for ch in status.channels):
        raise DeviceError("チャンネルが停止状態にありません。")
    if reason and status.last_stop != reason:
        raise DeviceError(f"停止理由は {status.last_stop} です。期待値は {reason} でした。")


def audition_scale(device: Device, profile) -> None:
    from .profiles import fold

    targets = [fold(profile, note) for note in SCALE]
    if any(target is None for target in targets):
        raise ValueError("このプロファイルの音域では全8音を試聴できません。")
    ms = min(max(200, profile.min_ms), profile.max_ms)
    device.direction(profile.id, profile.direction)
    for _, hz in targets:
        device.freq(profile.id, hz, ms)
        device.wait_idle((profile.id,), ms)


def hardware_test(device: Device, test_id: str, report=print) -> None:
    if test_id == "T01":
        report(device.status())
    elif test_id in ("T02", "T03", "T04", "T05"):
        channel = 1 if test_id in ("T02", "T04") else 2
        hz, ms = (50, 2000) if test_id in ("T02", "T03") else (440, 1000)
        device.freq(channel, hz, ms)
        report(device.wait_idle((channel,), ms))
    elif test_id in ("T06", "T07"):
        channel = 1 if test_id == "T06" else 2
        for note in SCALE:
            device.note(channel, note, 400)
            device.wait_idle((channel,), 400)
    elif test_id == "T08":
        device.sync(262, 330, 1500)
        report(device.wait_idle((1, 2), 1500))
    elif test_id == "T09":
        # Both scales use eight notes, with staggered changes in both directions.
        descending = SCALE[::-1]
        for index in range(0, len(SCALE), 2):
            device.note(1, SCALE[index], 300)
            device.note(2, descending[index], 500)
            device.wait_idle((1,), 300)
            device.note(1, SCALE[index + 1], 450)
            if device.status().channel(2).state != "playing":
                raise DeviceError("チャンネル 1 の切り替え時にチャンネル 2 が演奏中ではありません。")
            device.wait_idle((2,), 500)
            device.note(2, descending[index + 1], 300)
            if device.status().channel(1).state != "playing":
                raise DeviceError("チャンネル 2 の切り替え時にチャンネル 1 が演奏中ではありません。")
            device.wait_idle((1, 2), 450)
    elif test_id == "T10":
        device.sync(262, 330, 5000)
        device.wait(0.4)
        if any(ch.state != "playing" for ch in device.status().channels):
            raise DeviceError("STOP の前に両チャンネルが演奏中であることを確認できませんでした。")
        device.stop()
        require_idle(device.status(), "STOP")
    elif test_id == "T11":
        device.sync(262, 330, 5000)
        device.wait(0.15, heartbeat=False)
        if any(ch.state != "playing" for ch in device.status().channels):
            raise DeviceError("タイムアウト前に両チャンネルが演奏中であることを確認できませんでした。")
        device.wait(0.95, heartbeat=False)
        require_idle(device.status(), "TIMEOUT")
    elif test_id == "T12":
        report("発音開始後、5 秒以内に Pico 2 の USB を抜いて停止を観察してください。")
        device.sync(262, 330, 5000)
        end = device.clock() + 4.75
        while device.clock() < end:
            try:
                device.wait(0.05)
                device.status()
            except NoCommunication as exc:
                report(f"通信断を検出しました ({exc})。物理停止と再接続時の状態を確認してください。")
                return
        raise DeviceError("試験時間内に USB 通信断を検出できませんでした。")
    else:
        raise ValueError("未知の試験 ID です。")
    report("CLI の確認が終了しました。実機の観察結果を手順書に沿って記録してください。")

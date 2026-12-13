import argparse
import json
import math
import shlex
import sys
from contextlib import ExitStack
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from serial.tools import list_ports

from .device import DeviceError, Rejected, session
from .diagnostics import RATINGS, SWEEP_HZ, TEST_IDS, hardware_test, semitones, sweep


def positive(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("1 以上を指定してください。")
    return value


def nonnegative(text: str) -> int:
    value = int(text)
    if value < 0:
        raise argparse.ArgumentTypeError("0 以上を指定してください。")
    return value


def frequency(text: str) -> float:
    value = float(text)
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError("正の有限な周波数を指定してください。")
    return value


def parser_for_cli(*, interactive=False) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="motor_sound", description="Motor_Sound Pico 2 制御")
    if not interactive:
        parser.add_argument("--port", help="COM ポート。省略時は自動識別")
        parser.add_argument("--verbose", action="store_true", help="通信ログを標準エラーへ表示")
        parser.add_argument("--log", type=Path, help="通信ログの保存先")
    commands = parser.add_subparsers(dest="action")
    for name in ("status", "version", "stop"):
        commands.add_parser(name)
    if not interactive:
        commands.add_parser("ports", help="COM ポートを一覧表示")
        commands.add_parser("interactive", help="対話モードを起動（既定）")

    freq = commands.add_parser("freq", help="指定周波数を発音")
    freq.add_argument("channel", type=int, choices=range(1, 5))
    freq.add_argument("hz", type=frequency)
    freq.add_argument("ms", type=positive)
    note = commands.add_parser("note", help="MIDI ノートを発音")
    note.add_argument("channel", type=int, choices=range(1, 5))
    note.add_argument("number", type=int, metavar="MIDI")
    note.add_argument("ms", type=positive)
    sync = commands.add_parser("sync", help="2 チャンネルを同期開始")
    sync.add_argument("first_hz", type=frequency)
    sync.add_argument("second_hz", type=frequency)
    sync.add_argument("ms", type=positive)
    direction = commands.add_parser("dir", help="指定チャンネルを停止して方向を設定")
    direction.add_argument("channel", type=int, choices=range(1, 5))
    direction.add_argument("value", type=int, choices=(0, 1))

    test = commands.add_parser("test", help="指定した実機試験を 1 件実行")
    test.add_argument("test_id", type=str.upper, choices=TEST_IDS)
    scan = commands.add_parser("sweep", help="周波数を順に発音して CSV を保存")
    scan.add_argument("channel", type=int, choices=range(1, 5))
    mode = scan.add_mutually_exclusive_group()
    mode.add_argument("--frequencies", type=frequency, nargs="+", metavar="HZ")
    mode.add_argument("--semitones", type=int, nargs=2, metavar=("START", "END"))
    scan.add_argument("--ms", type=positive, default=1000)
    scan.add_argument("--rest-ms", type=nonnegative, default=1000)
    scan.add_argument("--direction", type=int, choices=(0, 1))
    scan.add_argument("--rate", action="store_true", help="各発音後に評価を入力")
    scan.add_argument("--output", type=Path, help="CSV の保存先")
    return parser


def review(channel) -> tuple[str, str]:
    print(f"{channel.requested_hz:.3f} Hz")
    for index, rating in enumerate(RATINGS, 1):
        print(f"{index}  {rating}")
    while True:
        value = input("評価番号（Enter で未評価）> ").strip()
        if not value:
            return RATINGS[-1], ""
        if value in "1234567" and len(value) == 1:
            return RATINGS[int(value) - 1], input("備考 > ").strip()
        print("1〜7 を入力してください。")


def show(data) -> None:
    print(json.dumps(asdict(data), ensure_ascii=False, indent=2))


def perform(device, args) -> None:
    if args.action == "status":
        show(device.status())
    elif args.action == "version":
        show(device.version)
    elif args.action == "stop":
        device.stop()
        print("STOP 応答を受信しました。")
    elif args.action == "dir":
        device.direction(args.channel, args.value)
        show(device.status())
    elif args.action == "freq":
        device.freq(args.channel, args.hz, args.ms)
        show(device.wait_idle((args.channel,), args.ms))
    elif args.action == "note":
        if not 0 <= args.number <= 127:
            raise ValueError("MIDI ノート番号は 0〜127 で指定してください。")
        device.note(args.channel, args.number, args.ms)
        show(device.wait_idle((args.channel,), args.ms))
    elif args.action == "sync":
        device.sync(args.first_hz, args.second_hz, args.ms)
        show(device.wait_idle((1, 2), args.ms))
    elif args.action == "test":
        hardware_test(device, args.test_id)
    elif args.action == "sweep":
        if args.semitones:
            frequencies = semitones(*args.semitones)
        else:
            frequencies = args.frequencies or SWEEP_HZ
        stamp = datetime.now().astimezone().strftime("%Y%m%d_%H%M%S_%f")
        output = args.output or Path("artifacts") / f"sweep_m{args.channel}_{stamp}.csv"
        print(f"CSV 保存先 {output}")
        sweep(device, output, args.channel, frequencies, args.ms, args.rest_ms,
              args.direction, review if args.rate else None)


def interactive(device) -> None:
    parser = parser_for_cli(interactive=True)
    print("Motor_Sound に接続しました。")
    print("status / version / stop / freq 1 440 1000 / note 1 69 1000")
    print("sync 262 330 1000 / dir 1 0 / T01〜T12 / sweep 1 --rate / help / quit")
    while True:
        try:
            line = input("motor_sound> ").strip()
        except EOFError:
            return
        if not line:
            continue
        if line.lower() in ("quit", "exit"):
            return
        if line.lower() in ("help", "?"):
            parser.print_help()
            continue
        if line.upper() in TEST_IDS:
            line = f"test {line.upper()}"
        try:
            args = parser.parse_args(shlex.split(line))
            perform(device, args)
        except SystemExit:
            continue
        except (Rejected, ValueError, FileExistsError) as exc:
            print(exc, file=sys.stderr)


def main(argv=None) -> int:
    args = parser_for_cli().parse_args(argv)
    try:
        if args.action == "ports":
            for port in sorted(list_ports.comports(), key=lambda item: item.device):
                ids = f" {port.vid:04X}:{port.pid:04X}" if port.vid is not None and port.pid is not None else ""
                print(f"{port.device}{ids}  {port.description}")
            return 0
        with ExitStack() as stack:
            stream = None
            if args.log:
                args.log.parent.mkdir(parents=True, exist_ok=True)
                stream = stack.enter_context(args.log.open("a", encoding="utf-8", buffering=1))

            def log(direction, message):
                stamp = datetime.now().astimezone().isoformat(timespec="milliseconds")
                line = f"{stamp} {direction} {message}"
                if stream:
                    print(line, file=stream)
                if args.verbose:
                    print(line, file=sys.stderr)

            logger = log if stream or args.verbose else None
            with session(args.port, logger) as device:
                if args.action in (None, "interactive"):
                    interactive(device)
                else:
                    perform(device, args)
        return 0
    except KeyboardInterrupt:
        print("中断しました。", file=sys.stderr)
        return 130
    except (DeviceError, OSError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1

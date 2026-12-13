"""Versioned local library and per-song preferences."""

import json
import os
import sys
import tempfile
from dataclasses import dataclass, fields
from pathlib import Path
from uuid import uuid4

from .midi import read_midi

APP_VERSION = "0.4.0"
PORTABLE = bool(getattr(sys, "frozen", False))
BUNDLE = Path(sys.executable).resolve().parent if PORTABLE else Path(__file__).resolve().parents[2]
DATA = BUNDLE / "data" if PORTABLE else BUNDLE / "config"
SAMPLE_DIR = BUNDLE / "samples"


def atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name + ".", delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def peak_polyphony(intervals):
    count = peak = 0
    for _, delta in sorted(edge for start, end in intervals for edge in ((start, 1), (end, -1))):
        count += delta
        peak = max(peak, count)
    return peak


def song_info(song):
    return {
        "format": song.format, "us": song.duration_us, "tracks": len(song.tracks),
        "channels": len(song.channels), "bpm": round(60_000_000 / song.tempos[0].us_per_beat, 1),
        "tempos": [[tempo.start_us, tempo.us_per_beat] for tempo in song.tempos],
        "notes": len(song.notes), "polyphony": peak_polyphony((n.start_us, n.end_us) for n in song.notes),
        "percussion": sum(n.percussion for n in song.notes),
    }


@dataclass(frozen=True)
class SongSettings:
    mode: str = "AUTO"
    routes: tuple = ()
    high_order: tuple = ()
    motors: tuple = (1, 2, 3, 4)
    muted: tuple = ()
    solo: int = 1
    rate: int = 100
    octave: int = 0
    priority: tuple = ()
    memo: str = ""

    @classmethod
    def from_json(cls, value):
        if not isinstance(value, dict):
            raise ValueError("曲別設定の形式が不正です。")
        args = {field.name: value[field.name] for field in fields(cls) if field.name in value}
        for key in ("high_order", "motors", "muted", "priority"):
            if key in args:
                args[key] = tuple(args[key])
        if "routes" in args:
            args["routes"] = tuple(tuple(route) for route in args["routes"])
        result = cls(**args)
        if (result.mode not in ("AUTO", "TRACK", "HIGH / LOW", "SOLO") or
                type(result.rate) is not int or not 50 <= result.rate <= 200 or
                type(result.octave) is not int or not -4 <= result.octave <= 4 or
                type(result.solo) is not int or result.solo not in range(1, 5) or
                not isinstance(result.memo, str)):
            raise ValueError("曲別設定の値が範囲外です。")
        for values in (result.high_order, result.motors, result.muted, result.priority):
            if any(type(n) is not int or n < 1 for n in values) or len(set(values)) != len(values):
                raise ValueError("曲別設定に不正な番号があります。")
        if any(n > 4 for n in result.high_order + result.motors + result.muted):
            raise ValueError("モーター番号は1〜4です。")
        for motor, track, channel in result.routes:
            if (type(motor) is not int or motor not in range(1, 5)
                    or (track is not None and (type(track) is not int or track < 1))
                    or (channel is not None and (type(channel) is not int or channel not in range(1, 17)))):
                raise ValueError("TRACK の設定が不正です。")
        return result


def inspect_song(path):
    path = path.resolve(strict=True)
    song = read_midi(path)
    title = song.tracks[0] if song.tracks else ""
    if title in ("", "Tempo", "Track 1"):
        title = path.stem
    return path, title, song_info(song)


class Library:
    def __init__(self, path, samples=SAMPLE_DIR):
        self.path, self.samples = path, samples
        self.backup = path.with_suffix(path.suffix + ".bak")
        self.warning = ""
        self.data = {"schema": 1, "songs": {}, "playlists": {}, "recent": [], "enabled": [1, 2, 3]}
        try:
            self.data = self.read(path)
        except FileNotFoundError:
            if self.backup.exists():
                self.recover()
        except (ValueError, OSError):
            self.recover()

    @staticmethod
    def read(path):
        data = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(data, dict) or data.get("schema") != 1 or
                not isinstance(data.get("songs"), dict) or not isinstance(data.get("playlists"), dict) or
                not isinstance(data.get("recent"), list) or not isinstance(data.get("enabled", [1, 2, 3]), list)):
            raise ValueError("ライブラリ形式が不正です。")
        for entry in data["songs"].values():
            if (not isinstance(entry, dict) or not isinstance(entry.get("path"), str)
                    or not isinstance(entry.get("title"), str) or not isinstance(entry.get("info"), dict)):
                raise ValueError("ライブラリの曲情報が不正です。")
        if any(not isinstance(queue, list) or any(not isinstance(key, str) for key in queue)
               for queue in data["playlists"].values()) or any(not isinstance(key, str) for key in data["recent"]):
            raise ValueError("プレイリスト形式が不正です。")
        if any(type(n) is not int or n not in range(1, 5) for n in data.get("enabled", [1, 2, 3])):
            raise ValueError("運用モーター番号が不正です。")
        return data

    def recover(self):
        try:
            self.data = self.read(self.backup)
            self.warning = "ライブラリをバックアップから復元しました。"
        except (OSError, ValueError):
            self.warning = "ライブラリが破損しています。元ファイルを退避し、空の一覧を使用します。"
        if self.path.is_file():
            backup = self.path.with_name(self.path.name + f".damaged-{uuid4().hex[:8]}")
            atomic_write(backup, self.path.read_bytes())
        self.save(keep_backup=True)

    def save(self, *, keep_backup=False):
        if self.path.is_file() and not keep_backup:
            atomic_write(self.backup, self.path.read_bytes())
        atomic_write(self.path, (json.dumps(self.data, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))

    @property
    def songs(self):
        return self.data["songs"]

    @property
    def playlists(self):
        return self.data["playlists"]

    def path_for(self, key):
        entry = self.songs[key]
        return self.samples / Path(entry["path"]).name if entry.get("sample") else Path(entry["path"])

    def find(self, path):
        identity = os.path.normcase(str(path.resolve()))
        return next((key for key in self.songs if os.path.normcase(str(self.path_for(key).resolve())) == identity), None)

    def register(self, path, title, info, *, replace_key=None):
        existing = self.find(path)
        if existing is not None and replace_key is not None and existing != replace_key:
            raise ValueError("このファイルは別の曲として登録されています。")
        if existing is not None and replace_key is None:
            return existing
        sample = path.parent == self.samples.resolve()
        key = replace_key or (f"sample:{path.name}" if sample else uuid4().hex)
        self.songs[key] = {**self.songs.get(key, {}), "path": path.name if sample else str(path),
                           "title": title, "info": info, "sample": sample}
        return key

    def unregister(self, key):
        self.songs.pop(key, None)
        for name in self.playlists:
            self.playlists[name] = [item for item in self.playlists[name] if item != key]
        self.data["recent"] = [item for item in self.data["recent"] if item != key]

    def mark_played(self, key):
        self.data["recent"] = [key] + [item for item in self.data["recent"] if item != key][:49]

    def settings(self, key):
        return SongSettings.from_json(self.songs[key].get("settings", {}))

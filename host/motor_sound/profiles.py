import csv
import json
import math
import os
import tempfile
from dataclasses import asdict, dataclass, replace
from importlib.resources import files
from pathlib import Path

from .diagnostics import RATINGS

MIN_HZ, MAX_HZ = 50, 1000
MAX_NOTE_MS = 5000
ROLES = ("melody", "countermelody", "accompaniment", "bass", "any")
PROFILE_PATH = Path("config/motor_profiles.local.json")
NOTE_NAMES = ("C", "C♯", "D", "D♯", "E", "F", "F♯", "G", "G♯", "A", "A♯", "B")


def midi_hz(note: int) -> float:
    return 440 * 2 ** ((note - 69) / 12)


def note_name(note: int) -> str:
    return f"{NOTE_NAMES[note % 12]}{note // 12 - 1}"


@dataclass(frozen=True)
class MotorProfile:
    id: int
    name: str
    enabled: bool = True
    min_hz: float = MIN_HZ
    max_hz: float = MAX_HZ
    recommended_min_hz: float = 261.6255653005986
    recommended_max_hz: float = 987.7666025122483
    min_note: int = 60
    max_note: int = 83
    pitch_factor: float = 1.0
    octave_shift: int = 0
    role: str = "any"
    direction: int = 0
    min_ms: int = 1
    max_ms: int = MAX_NOTE_MS
    avoid_hz: tuple[tuple[float, float], ...] = ()
    evaluated: bool = False
    observations: tuple[tuple[float, str], ...] = ()
    model: str = ""

    def __post_init__(self):
        if (
            type(self.id) is not int or self.id < 1 or not isinstance(self.name, str)
            or not self.name.strip() or type(self.enabled) is not bool or type(self.evaluated) is not bool
            or any(type(value) not in (int, float) or not math.isfinite(value) for value in (
                self.min_hz, self.max_hz, self.recommended_min_hz, self.recommended_max_hz, self.pitch_factor
            ))
            or not MIN_HZ <= self.min_hz <= self.recommended_min_hz <= self.recommended_max_hz <= self.max_hz <= MAX_HZ
            or not 0 < self.pitch_factor <= 16
            or any(type(value) is not int for value in (
                self.min_note, self.max_note, self.octave_shift, self.direction, self.min_ms, self.max_ms
            ))
            or not 0 <= self.min_note <= self.max_note <= 127 or not -10 <= self.octave_shift <= 10
            or self.role not in ROLES or not isinstance(self.model, str)
            or self.direction not in (0, 1) or not 1 <= self.min_ms <= self.max_ms <= MAX_NOTE_MS
        ):
            raise ValueError("モータープロファイルの値が範囲外です。")
        if any(not MIN_HZ <= low <= high <= MAX_HZ for low, high in self.avoid_hz):
            raise ValueError("苦手な周波数帯が範囲外です。")
        if any(not MIN_HZ <= hz <= MAX_HZ or rating not in RATINGS for hz, rating in self.observations):
            raise ValueError("評価データが不正です。")
        if self.evaluated and not any(rating != RATINGS[-1] for _, rating in self.observations):
            raise ValueError("評価済み設定には観察結果が必要です。")

    def preview_hz(self, hz: float) -> float:
        if not math.isfinite(hz) or not self.min_hz <= hz <= self.max_hz:
            raise ValueError(f"{self.name} の試聴範囲は {self.min_hz:g}–{self.max_hz:g} Hz です。")
        return hz

    def playable(self, note: int) -> float | None:
        if not self.min_note <= note <= self.max_note:
            return None
        hz = midi_hz(note) * self.pitch_factor
        if (self.recommended_min_hz <= hz <= self.recommended_max_hz
                and not any(low <= hz <= high for low, high in self.avoid_hz)):
            return hz
        return None


def fold(profile: MotorProfile, note: int, shift: int | None = None) -> tuple[int, float] | None:
    preferred = profile.octave_shift if shift is None else shift
    candidates = range(note % 12, 128, 12)
    for candidate in sorted(candidates, key=lambda n: (abs(n - note - 12 * preferred), abs(n - note), n)):
        hz = profile.playable(candidate)
        if hz is not None:
            return candidate, hz
    return None


def source_shift(profile: MotorProfile, counts: dict[int, int]) -> int:
    def rank(shift):
        same_octave = sum(count for note, count in counts.items()
                          if profile.playable(note + shift * 12) is not None)
        return -same_octave, abs(shift - profile.octave_shift), abs(shift), shift
    # A zero user correction allows a common shift inferred for each MIDI voice.
    if profile.octave_shift:
        return profile.octave_shift
    return min(range(-10, 11), key=rank)


def expanded_profiles(profiles: tuple[MotorProfile, ...]) -> tuple[MotorProfile, ...]:
    defaults = default_profiles()
    result = {profile.id: profile for profile in defaults}
    result.update((profile.id, profile) for profile in profiles)
    return tuple(result[index] for index in sorted(result))


def default_profiles() -> tuple[MotorProfile, ...]:
    return _parse_profiles(files("motor_sound").joinpath("default_profiles.json").read_text(encoding="utf-8"))


def _parse_profiles(content):
    data = json.loads(content)
    if data["schema"] != 1:
        raise ValueError
    profiles = []
    for entry in data["motors"]:
        for key in ("avoid_hz", "observations"):
            if key in entry:
                entry[key] = tuple(tuple(item) for item in entry[key])
        profiles.append(MotorProfile(**entry))
    if not profiles or len({profile.id for profile in profiles}) != len(profiles):
        raise ValueError
    return tuple(sorted(profiles, key=lambda profile: profile.id))


def load_profiles(path: Path = PROFILE_PATH) -> tuple[MotorProfile, ...]:
    try:
        content = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        content = files("motor_sound").joinpath("default_profiles.json").read_text(encoding="utf-8")
    try:
        profiles = _parse_profiles(content)
        return expanded_profiles(profiles)
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"モータープロファイルを読めません ({path})。") from exc


def load_player_settings(path: Path = PROFILE_PATH) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("player", {})
    except (FileNotFoundError, ValueError, AttributeError):
        return {}


def save_profiles(profiles: tuple[MotorProfile, ...], path: Path = PROFILE_PATH,
                  *, settings: dict | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"schema": 1, "motors": [asdict(profile) for profile in profiles]}
    if settings is not None:
        payload["player"] = settings
    if any(profile.id > 2 for profile in profiles) and path.is_file():
        original = path.read_bytes()
        if all(profile.id <= 2 for profile in _parse_profiles(original)):
            try:
                with path.with_name(path.name + ".phase4a.bak").open("xb") as backup:
                    backup.write(original)
            except FileExistsError:
                pass
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=path.parent,
                                     prefix=path.name + ".", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(payload, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
        except BaseException:
            stream.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def read_observations(path: Path, profile: MotorProfile) -> tuple[tuple[float, str], ...]:
    with path.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        if not {"channel", "requested_hz", "rating"} <= set(reader.fieldnames or ()):
            raise ValueError("Motor_Sound のスイープ CSV を指定してください。")
        entries = {}
        for row in reader:
            if int(row["channel"]) != profile.id:
                continue
            hz, rating = float(row["requested_hz"]), row["rating"]
            if not profile.min_hz <= hz <= profile.max_hz or rating not in RATINGS:
                raise ValueError("CSV の周波数または評価が不正です。")
            entries[hz] = rating
    if not entries:
        raise ValueError(f"Motor {profile.id} の評価がありません。")
    return tuple(sorted(entries.items()))


def apply_observations(profile: MotorProfile, observations: tuple[tuple[float, str], ...]) -> MotorProfile:
    # Endpoints are tested frequencies; points between them retain their individual ratings.
    runs, run = [], []
    for hz, rating in observations:
        if rating == RATINGS[0]:
            run.append(hz)
        elif run:
            runs.append(run)
            run = []
    if run:
        runs.append(run)
    audited = any(rating != RATINGS[-1] for _, rating in observations)
    if not runs:
        return replace(profile, observations=observations, evaluated=audited)
    widest = max(runs, key=lambda sample: (len(sample), sample[-1] - sample[0]))
    if len(widest) < 2:
        return replace(profile, observations=observations, evaluated=audited)
    return replace(profile, recommended_min_hz=widest[0], recommended_max_hz=widest[-1],
                   observations=observations, evaluated=audited)


def sweep_points(start: float, end: float, step: float | None) -> tuple[float, ...]:
    if not MIN_HZ <= start <= end <= MAX_HZ or (step is not None and not math.isfinite(step)):
        raise ValueError("開始・終了周波数を 50–1000 Hz に設定してください。")
    if step is None:
        count = math.floor(12 * math.log2(end / start) + 1e-10) + 1
        return tuple(min(end, start * 2 ** (index / 12)) for index in range(count))
    if step <= 0 or step < (end - start) / 499:
        raise ValueError("周波数刻みを正の値にし、試験点を 500 件以内にしてください。")
    return tuple(min(end, start + index * step)
                 for index in range(math.floor((end - start) / step + 1e-10) + 1))

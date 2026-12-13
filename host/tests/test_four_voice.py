from dataclasses import replace
from pathlib import Path

import pytest

from motor_sound.arrangement import Assignment, arrange
from motor_sound.midi import read_midi
from motor_sound.profiles import default_profiles, load_profiles, save_profiles


@pytest.mark.parametrize("count", [1, 2, 3, 4])
def test_enabled_motor_count(count):
    song = read_midi(Path("samples/09_quartet.mid"))
    profiles = tuple(replace(p, enabled=p.id <= count) for p in default_profiles())
    result = arrange(song, profiles)
    assert len([t for t in result.tones if t.start_us == 0]) == count
    assert result == arrange(song, profiles)


def test_reserved_voice_can_move_to_the_only_motor_that_can_play_it():
    song = read_midi(Path("samples/09_quartet.mid"))
    first, second, third, fourth = default_profiles()
    profiles = (first, second, replace(third, enabled=True),
                replace(fourth, enabled=True, min_note=76, max_note=76))
    result = arrange(song, profiles)
    beginning = {tone.motor: tone.note for tone in result.tones if tone.start_us == 0}
    assert len(beginning) == 4 and beginning[4] == 76 and len(set(beginning.values())) == 4


def test_custom_high_low_order_and_overflow():
    song = read_midi(Path("samples/11_polyphony_overflow.mid"))
    profiles = tuple(replace(p, enabled=True) for p in default_profiles())
    result = arrange(song, profiles, Assignment("HIGH / LOW", high_order=(4, 3, 2, 1)))
    start = {tone.motor: tone.source.number for tone in result.tones if tone.start_us == 0}
    assert [start[ch] for ch in (4, 3, 2, 1)] == [74, 71, 67, 64]
    assert result.counts.polyphony == 5


def test_migration_keeps_user_profiles_and_original_bytes(tmp_path):
    path = tmp_path / "profiles.json"
    first, second, _, _ = default_profiles()
    first = replace(first, name="User M1", avoid_hz=((300, 310),), direction=1)
    save_profiles((first, second), path, settings={"mode": "TRACK"})
    original = path.read_bytes()
    expanded = load_profiles(path)
    assert expanded[:2] == (first, second)
    assert len(expanded) == 4 and all(not p.enabled and not p.evaluated for p in expanded[2:])
    assert path.read_bytes() == original
    save_profiles(expanded, path, settings={"mode": "TRACK"})
    assert path.with_name("profiles.json.phase4a.bak").read_bytes() == original

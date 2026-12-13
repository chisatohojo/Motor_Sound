from dataclasses import replace
from pathlib import Path

import mido
import pytest

from motor_sound.arrangement import Assignment, Route, arrange
from motor_sound.midi import read_midi
from motor_sound.profiles import (apply_observations, default_profiles, fold, load_profiles, midi_hz,
                                  read_observations, save_profiles, sweep_points)

SAMPLES = Path("samples")


def test_tempo_and_tracks():
    song = read_midi(SAMPLES / "05_tempo_changes.mid")
    assert song.format == 1 and song.tracks == ("Tempo", "Scale")
    assert song.channels == (1,) and len(song.notes) == 8
    assert [point.us_per_beat for point in song.tempos] == [600000, 380000, 730000]
    assert song.notes[3].start_us == 1240000
    assert song.duration_us == song.notes[-1].end_us
    assert song.programs[0].track == 2


def test_type_zero_velocity_zero_and_overlap(tmp_path):
    midi = mido.MidiFile(type=0, ticks_per_beat=480)
    track = midi.add_track("Layer")
    track.extend([
        mido.Message("program_change", program=42),
        mido.Message("note_on", note=60, velocity=20),
        mido.Message("note_on", note=60, velocity=80, time=120),
        mido.Message("note_on", note=60, velocity=0, time=120),
        mido.Message("note_off", note=60, time=120),
        mido.Message("note_on", channel=9, note=38, velocity=90, time=120),
        mido.Message("note_off", channel=9, note=38, time=120),
    ])
    path = tmp_path / "test.mid"
    midi.save(path)
    song = read_midi(path)
    assert [(n.start_us, n.end_us, n.velocity, n.program) for n in song.notes[:2]] == [
        (0, 250000, 20, 42), (125000, 375000, 80, 42)
    ]
    assert song.notes[-1].percussion and song.channels == (1, 10)
    result = arrange(song, default_profiles())
    assert result.counts.percussion == 1
    assert all(not tone.source.percussion for tone in result.tones)
    assert all(sum(t.start_us <= point < t.end_us for t in result.tones) <= 1
               for point in (0, 125000, 250000))


@pytest.mark.parametrize(("mode", "expected"), [
    ("AUTO", {1: 72, 2: 60}), ("HIGH / LOW", {1: 72, 2: 60}), ("SOLO", {2: 60}),
])
def test_polyphony_modes(mode, expected):
    song = read_midi(SAMPLES / "07_polyphony.mid")
    profiles = default_profiles()
    options = Assignment(mode, solo=2)
    result = arrange(song, profiles, options)
    assert {t.motor: t.source.number for t in result.tones if t.start_us == 0} == expected
    assert result.counts.original == 8 and result.counts.adopted == 2 * len(expected)
    assert result.counts.polyphony == 8 - result.counts.adopted
    assert arrange(song, profiles, options) == result


def test_track_mute_and_auto_melodic_priority():
    song = read_midi(SAMPLES / "04_original.mid")
    profiles = default_profiles()
    auto = arrange(song, profiles)
    assert {t.source.track for t in auto.tones if t.motor == 1} == {2}
    assert {t.source.track for t in auto.tones if t.motor == 2} == {3}
    track = arrange(song, profiles, Assignment("TRACK", (Route(1, channel=2), Route(2, track=2)),
                                               muted=frozenset({2})))
    assert {t.source.channel for t in track.tones} == {2}
    assert {t.motor for t in track.tones} == {1}
    assert track.counts.filtered == 12


def test_high_low_keeps_motor_two_as_low_when_motor_one_muted():
    song = read_midi(SAMPLES / "07_polyphony.mid")
    result = arrange(song, default_profiles(), Assignment("HIGH / LOW", muted=frozenset({1})))
    assert [(tone.motor, tone.source.number) for tone in result.tones] == [(2, 60), (2, 62)]


def test_octave_settings_and_unplayable_profile():
    first, second = default_profiles()[:2]
    assert fold(first, 48) == (60, midi_hz(60))
    assert fold(first, 95) == (83, midi_hz(83))
    assert fold(replace(first, octave_shift=1), 69)[0] == 81
    assert fold(replace(first, min_note=61, max_note=61), 60) is None
    song = read_midi(SAMPLES / "06_octaves.mid")
    result = arrange(song, (first, second))
    assert result.counts.folded >= 6
    for tone in result.tones:
        assert tone.note % 12 == tone.source.number % 12
        assert 60 <= tone.note <= 83


def test_invalid_supported_and_unsupported_midi(tmp_path):
    path = tmp_path / "wrong.mid"
    path.write_bytes(b"")
    with pytest.raises(ValueError, match="読み込めません"):
        read_midi(path)
    unsupported = mido.MidiFile(type=2)
    unsupported.add_track()
    unsupported.save(path)
    with pytest.raises(ValueError, match="Type 2"):
        read_midi(path)
    unsupported.type = 1
    unsupported.ticks_per_beat = -24
    unsupported.save(path)
    with pytest.raises(ValueError, match="SMPTE"):
        read_midi(path)
    unsupported.ticks_per_beat = 480
    unsupported.save(path)
    with pytest.raises(ValueError, match="音符"):
        read_midi(path)


def test_profiles_and_observations(tmp_path):
    first, second = default_profiles()[:2]
    path = tmp_path / "sweep.csv"
    path.write_text("channel,requested_hz,rating\n1,262,正常発音\n1,294,正常発音\n"
                    "1,330,ガタつき\n1,349,未評価\n2,440,正常発音\n", encoding="utf-8")
    observations = read_observations(path, first)
    result = apply_observations(first, observations)
    assert result.evaluated and result.recommended_min_hz == 262 and result.recommended_max_hz == 294
    assert result.observations[-1] == (349, "未評価")
    assert not apply_observations(first, ((350, "未評価"),)).evaluated
    path = tmp_path / "profiles.json"
    save_profiles((result, second), path)
    assert load_profiles(path)[:2] == (result, second)
    assert sweep_points(50, 100, 25) == (50, 75, 100)
    assert len(sweep_points(440, 880, None)) == 13

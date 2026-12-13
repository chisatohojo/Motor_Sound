from dataclasses import asdict
from pathlib import Path
from shutil import copyfile

import pytest

from motor_sound.analysis import Timeline, summarize
from motor_sound.arrangement import Assignment, arrange
from motor_sound.library import Library, SongSettings, inspect_song
from motor_sound.midi import read_midi
from motor_sound.profiles import default_profiles


def test_unicode_registration_move_unregistration_and_preservation(tmp_path):
    folder = tmp_path / "日本語の曲"
    folder.mkdir()
    original = folder / "演奏.mid"
    copyfile(Path("samples/09_quartet.mid"), original)
    content = original.read_bytes()
    lib = Library(tmp_path / "library.json")
    key = lib.register(*inspect_song(original))
    assert lib.register(*inspect_song(original)) == key
    lib.playlists["試聴"] = [key, key]
    lib.songs[key]["settings"] = asdict(SongSettings(rate=140, motors=(1, 3), octave=1,
                                                      priority=(4, 2), memo="調整済み"))
    lib.mark_played(key)
    lib.save()
    lib = Library(lib.path)
    moved = original.with_name("移動済.mid")
    original.rename(moved)
    assert not lib.path_for(key).exists()
    assert lib.register(*inspect_song(moved), replace_key=key) == key
    assert lib.playlists["試聴"] == [key, key]
    assert lib.settings(key).motors == (1, 3)
    assert lib.settings(key).memo == "調整済み"
    lib.unregister(key)
    assert moved.read_bytes() == content and not lib.playlists["試聴"]


def test_corrupted_midi_is_rejected_and_backup_restores_library(tmp_path):
    corrupt = tmp_path / "broken.mid"
    corrupt.write_bytes(b"no MIDI")
    with pytest.raises(ValueError, match="MIDI"):
        inspect_song(corrupt)
    path = tmp_path / "library.json"
    lib = Library(path)
    lib.playlists["保全"] = []
    lib.save()
    lib.playlists["後"] = []
    lib.save()
    path.write_text("{bad JSON", encoding="utf-8")
    lib = Library(path)
    assert "復元" in lib.warning and list(lib.playlists) == ["保全"]
    assert list(tmp_path.glob("library.json.damaged-*"))[0].read_text(encoding="utf-8") == "{bad JSON"
    assert list(Library(path).playlists) == ["保全"]


def test_analysis_aggregates_unique_notes_and_caps_long_rendering():
    from dataclasses import replace

    profiles = tuple(replace(p, enabled=p.id <= 3) for p in default_profiles())
    song = read_midi(Path("samples/11_polyphony_overflow.mid"))
    arrangement = arrange(song, profiles, Assignment(octave=1, priority=(2,)))
    counts = arrangement.counts
    window, peak, usage, rows = summarize(song, arrangement, 100)
    assert counts.original == 13 and counts.adopted == 6 and counts.polyphony == 7
    assert peak == 3 and 4 not in usage
    assert sum(row[8] for row in rows) == counts.adopted
    assert sum(row[9] for row in rows) == counts.polyphony
    assert window.events
    stress = read_midi(Path("samples/12_four_channel_stress.mid"))
    timeline = Timeline(stress.notes, lambda note: note.end_us)
    assert len(timeline.visible(0, stress.duration_us)) <= 160
    assert timeline.visible(stress.duration_us - 300000, stress.duration_us)

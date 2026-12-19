from dataclasses import replace

import numpy as np
import pytest
import soundfile as sf

from motor_sound.midi import read_midi
from motor_sound.player import Capability, Window
from motor_sound.profiles import MotorProfile
from motor_sound.studio_analysis import Analysis, analyze, fft_notes, harmonic
from motor_sound.studio_arrange import COUNTS, arrange_studio, studio_profiles
from motor_sound.studio_project import load_motor, read_project, save_motor, sidecar, write_project
from motor_sound.studio_structure import assist, structure
from motor_sound.transcription import Estimate


def notes():
    return tuple(Estimate(i * .48, i * .48 + .33, pitch, .9, .9,
                          "bass" if pitch == 60 else "melody" if pitch == 69 else "harmony")
                 for i in range(8) for pitch in range(60, 70))


@pytest.mark.parametrize("count", COUNTS)
def test_virtual_polyphony_and_midi_tracks(tmp_path, count):
    profiles = studio_profiles((), count)
    arrangement = arrange_studio(notes(), 4, profiles, "HARMONY")
    assert len(arrangement.tones) == 8 * count
    assert len({t.source.id for t in arrangement.tones}) == len(arrangement.tones)
    path = tmp_path / "カノン.mid"
    save_motor(path, arrangement, count, 4)
    song = read_midi(path)
    assert song.studio and len(song.tracks) == count + 1
    assert len(song.notes) == len(arrangement.tones) and not any(n.percussion for n in song.notes)


def test_motor_events_round_trip_and_fail_closed(tmp_path):
    profiles = tuple(MotorProfile(i, str(i), pitch_factor=1.003) for i in range(1, 4))
    arrangement = arrange_studio(notes(), 4, profiles)
    path = tmp_path / "演奏.mid"
    save_motor(path, arrangement, 3, 4)
    song = read_midi(path)
    readback = load_motor(path, song, profiles)
    events = lambda a: [(e.at_ms, e.tone.motor, e.millihz, e.duration_ms)
                        for e in Window(a, 4_000_000, 0, 100, Capability(channels=4)).events]
    assert events(readback) == events(arrangement)
    with pytest.raises(ValueError, match="有効モーター"):
        load_motor(path, song, (*profiles[:2], replace(profiles[2], enabled=False)))
    with pytest.raises(ValueError, match="プロファイル"):
        load_motor(path, song, tuple(replace(p, pitch_factor=1.01) for p in profiles))
    sidecar(path).unlink()
    with pytest.raises(ValueError, match="関連 JSON"):
        load_motor(path, song, profiles)


def test_optimized_phrase_preserves_melody_and_respects_duration():
    material = (Estimate(0, 1.1, 62, .9, .9, "harmony"), Estimate(.08, .50, 72, .9, .9, "melody"),
                Estimate(.52, 9, 74, .9, .9, "melody"))
    profile = MotorProfile(1, "M1", max_ms=700, avoid_hz=((513, 524),))
    result = arrange_studio(material, 9, (profile,), "MELODY")
    assert [t.source.number for t in result.tones] == [72, 74]
    assert all(t.end_us - t.start_us <= 700000 and not 513 <= t.hz <= 524 for t in result.tones)


def test_reference_and_structure_are_candidates_without_new_notes():
    tune = tuple(Estimate(i * .5, i * .5 + .3, pitch, .9, .9, "melody")
                 for i, pitch in enumerate([60, 64, 67, 65, 60, 64, 67, 65] * 2))
    musical = structure(tune, 8)
    assert musical.bpm and musical.beats and musical.keys
    score = tuple(replace(n, note=n.note - 2, start=n.start * .95, end=n.end * .95) for n in tune)
    adjusted, result = assist(tune, score)
    assert result.transpose == 2 and result.confidence > .8
    assert len(adjusted) == len(tune)
    assert assist(tune, score[:2])[1].warning


def test_audio_checkpoint_resume_cancel_and_japanese_paths(tmp_path):
    path = tmp_path / "テスト音源.wav"
    samples = (.3 * np.sin(2 * np.pi * 440 * np.arange(22050) / 22050)).astype(np.float32)
    sf.write(path, samples, 22050)
    cache = tmp_path / "キャッシュ"
    detected = analyze(path, cache, "STANDARD", "FFT POLY")
    assert any(note.note == 69 for note in detected.corrected)
    assert analyze(path, cache, "STANDARD", "FFT POLY") == detected
    with pytest.raises(InterruptedError):
        analyze(path, cache, "STANDARD", "FFT POLY", cancel=lambda: True)
    project = tmp_path / "再編集.json"
    write_project(project, detected, path, {"mode": "STANDARD"})
    assert read_project(project) == (path, {"mode": "STANDARD"}, detected)
    assert len(harmonic(samples)) == len(samples) and fft_notes(samples)


def test_resource_failure_cancel_and_invalid_audio(tmp_path, monkeypatch):
    import motor_sound.studio_analysis as engine

    monkeypatch.setattr(engine, "memory_available", lambda: 1000)
    with pytest.raises(MemoryError):
        engine.check_memory()
    path = tmp_path / "bad.wav"
    sf.write(path, np.array([np.nan] * 64), 22050, subtype="FLOAT")
    monkeypatch.setattr(engine, "memory_available", lambda: None)
    with pytest.raises(ValueError, match="無効なサンプル"):
        analyze(path, tmp_path / "cache", "STANDARD", "FFT POLY")


def test_missing_cuda_uses_cpu_without_model_download(tmp_path, monkeypatch):
    import onnxruntime

    monkeypatch.setattr(onnxruntime, "get_available_providers", lambda: ["CPUExecutionProvider"])
    source = tmp_path / "tone.wav"
    samples = .3 * np.sin(2 * np.pi * 440 * np.arange(22050) / 22050)
    sf.write(source, samples, 22050)
    result = analyze(source, tmp_path / "cache", "HIGH", device="CUDA")
    assert result.provider == "CPUExecutionProvider (CUDA 利用不可)"
    assert any(n.note == 69 for n in result.corrected)

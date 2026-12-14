from dataclasses import replace
from hashlib import sha256

import numpy as np
import pytest
import soundfile as sf

from motor_sound.midi import read_midi
from motor_sound.music_voices import motor_arrangement, voices
from motor_sound.profiles import default_profiles
from motor_sound.transcription import BasicPitch, Estimate, RATE, convert_rate, open_audio, save_midi


@pytest.fixture(scope="module")
def basic_pitch():
    return BasicPitch()


def audio(rate=RATE):
    samples = np.zeros(2 * rate, np.float32)
    for i, frequency in enumerate((261.63, 329.63, 440)):
        t = np.arange(round(.3 * rate)) / rate
        length = len(t)
        origin = round((.15 + i * .48) * rate)
        samples[origin: origin + length] = .45 * np.sin(2 * np.pi * frequency * t) * np.minimum(t * 90, 1)
    return samples


@pytest.mark.parametrize("rate", [44100, 48000])
def test_resample_then_onnx_cpu(basic_pitch, rate):
    mono = audio(rate)
    converted = convert_rate(np.column_stack((mono, mono)), rate)
    assert len(converted) == 2 * RATE
    notes = basic_pitch.transcribe(converted, "STANDARD").notes
    assert {60, 64, 69} <= {n.note for n in notes}
    assert basic_pitch.session.get_providers() == ["CPUExecutionProvider"]


@pytest.mark.parametrize("suffix", ["wav", "flac", "mp3"])
def test_audio_file_roundtrip_preserves_source_and_writes_midi(basic_pitch, tmp_path, suffix):
    source = tmp_path / f"音声.{suffix}"
    sf.write(source, audio(44100), 44100)
    digest = sha256(source.read_bytes()).digest()
    results = basic_pitch.transcribe(open_audio(source), "MUSIC")
    output = tmp_path / "採譜.mid"
    save_midi(output, voices(results.notes))
    assert {60, 64, 69} <= {n.number for n in read_midi(output).notes}
    assert digest == sha256(source.read_bytes()).digest()


def test_silence_returns_no_notes(basic_pitch):
    assert not basic_pitch.transcribe(np.zeros(3 * RATE, np.float32), "QUALITY").notes


@pytest.mark.parametrize("count", (1, 2, 3, 4))
def test_polyphony_and_disabled_channels(count):
    profiles = tuple(replace(p, enabled=p.id <= count) for p in default_profiles())
    sequence = tuple(Estimate(i * .45 + delay, i * .45 + .39 + delay, pitch + i % 3, level, level)
                     for i in range(5) for pitch, level, delay in ((49, .80, 0), (62, .59, .010),
                     (69, .91, .018), (81, .53, .022)))
    tagged, arranged = motor_arrangement(tuple(sorted(sequence, key=lambda n: n.start)), 2.5, profiles, "QUALITY")
    assert {n.voice for n in tagged} >= {"melody", "bass"}
    assert {e.motor for e in arranged.tones} == set(range(1, count + 1))
    for ch in range(1, count + 1):
        lane = [tone for tone in arranged.tones if tone.motor == ch]
        assert all(a.end_us <= b.start_us for a, b in zip(lane, lane[1:]))

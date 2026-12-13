import numpy as np
import pytest

from motor_sound.audio_pitch import Analyzer, PitchSettings, cents


def signal(rate, count, frequencies, *, offset=0, noise=0, dc=0, seed=17):
    t = (np.arange(count) + offset) / rate
    mixed = sum(amplitude * np.sin(2 * np.pi * hz * t) for hz, amplitude in frequencies)
    return np.asarray(mixed + dc + np.random.default_rng(seed).normal(0, noise, count), dtype=np.float32)


def analyze(frequencies, *, rate=48000, noise=0, dc=0, mode="POLY", stereo=False, window=4096):
    audio = signal(rate, window, frequencies, noise=noise, dc=dc)
    if stereo:
        audio = np.column_stack((audio, -audio))
    settings = PitchSettings(mode=mode, window=window, settle_ms=0, voices=4)
    return Analyzer(rate, 2 if stereo else 1, settings).feed(audio.tobytes(), 0)


@pytest.mark.parametrize("hz", (262, 440, 880))
@pytest.mark.parametrize("rate", (44100, 48000))
def test_sine_frequency_and_opposite_phase_stereo(hz, rate):
    result = analyze([(hz, 0.6)], rate=rate, stereo=True, dc=0.08)
    assert len(result.stable) == 1
    assert cents(result.stable[0].hz, hz) < 3


def test_harmonics_and_noise_are_suppressed_in_pitch_modes():
    wave = [(262, 0.4), (524, 0.28), (786, 0.17), (1048, 0.08)]
    result = analyze(wave, noise=0.013)
    assert [pitch.note for pitch in result.stable] == [60]
    assert len(analyze(wave, mode="SPECTRUM").stable) == 4


@pytest.mark.parametrize("count", [2, 3, 4, 5, 6])
def test_mixed_notes_limit_and_accuracy(count):
    source = [(196, .20), (262, .17), (330, .15), (440, .13), (554, .11), (622, .10)]
    result = analyze(source[:count], noise=0.008)
    assert len(result.stable) == min(4, count)
    for hz, _ in source[:4 if count > 4 else count]:
        assert any(cents(pitch.hz, hz) < 4 for pitch in result.stable)


def test_band_candidates_have_distinct_band_numbers():
    result = analyze([(145, .25), (425, .30), (875, .16)], mode="BAND")
    assert {pitch.band for pitch in result.stable} == {0, 1, 2}


def test_silence_gate_dc_volume_and_pitch_changes():
    rate, step = 48000, 960
    analyzer = Analyzer(rate, 1, PitchSettings())
    stable = []
    for i in range(160):
        hz = 262 * 2 ** ((i // 20) / 12)
        level = .05 + .35 * (i % 20) / 20
        audio = signal(rate, step, [(hz, level)], offset=i * step)
        result = analyzer.feed(audio.tobytes(), i * .02)
        if i % 20 == 19:
            stable.append(result.stable[0].note)
    assert stable == list(range(60, 68))
    result = analyzer.feed(np.full(step, .06, dtype=np.float32).tobytes(), 3.2)
    assert result.silent and result.stable == ()


def test_long_glissando_memory_and_monotonic_pitch():
    rate, step = 48000, 960
    settings = PitchSettings(mode="MELODY", settle_ms=20, quantize=False)
    analyzer = Analyzer(rate, 1, settings)
    t = np.arange(rate * 30) / rate
    samples = (.2 * np.sin(2 * np.pi * (220 * t + 3 * t * t))).astype(np.float32)
    measured = []
    for i in range(0, len(samples), step):
        frame = analyzer.feed(samples[i:i + step].tobytes(), (i + step) / rate)
        if frame and frame.stable:
            measured.append(frame.stable[0].hz)
    assert len(analyzer.samples) == settings.window
    assert len(measured) > 1400
    assert abs(measured[-1] - 400) < 2

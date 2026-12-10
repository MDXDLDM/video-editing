import wave

import numpy as np

from core.detect import detect_silences, load_wav

SR = 8000


def _tone(duration_s: float, amplitude: float = 0.5) -> np.ndarray:
    time = np.arange(int(duration_s * SR)) / SR
    return amplitude * np.sin(2 * np.pi * 220 * time)


def _noise(duration_s: float, sigma: float = 0.001) -> np.ndarray:
    return np.random.default_rng(3).normal(0, sigma, int(duration_s * SR)).astype(np.float32)


def _assert_near(actual_ms: int, expected_ms: int, tolerance_ms: int = 40) -> None:
    assert abs(actual_ms - expected_ms) <= tolerance_ms, f"{actual_ms} vs {expected_ms}"


def test_detects_silences_between_speech():
    samples = np.concatenate([_noise(0.5), _tone(1.0), _noise(1.0), _tone(1.0), _noise(0.5)])
    detection = detect_silences(samples, SR)

    assert detection.usable
    assert detection.dynamic_range_db > 8
    assert len(detection.silences) == 3

    expected = [(0, 500), (1500, 2500), (3500, 4000)]
    for silence, (start, end) in zip(detection.silences, expected):
        _assert_near(silence.start_ms, start)
        _assert_near(silence.end_ms, end)


def test_constant_signal_is_left_untouched():
    samples = np.random.default_rng(9).normal(0, 0.05, SR * 3).astype(np.float32)
    detection = detect_silences(samples, SR)

    assert not detection.usable  # 分布拉不开，无法可靠区分
    assert detection.silences == ()


def test_transient_spikes_split_silence_instead_of_discarding_it():
    # 安静底噪 + 孤立喀嗒声：RMS 仍低于阈值，但峰值超线 → 应切开而不是整段废弃
    samples = np.random.default_rng(7).normal(0, 0.008, SR * 2).astype(np.float32)
    samples[int(0.7 * SR)] = 0.2
    samples[int(1.3 * SR)] = 0.2
    tail = np.concatenate([_tone(0.5, amplitude=0.5), samples])

    detection = detect_silences(tail, SR)

    assert len(detection.silences) == 3
    _assert_near(detection.silences[0].start_ms, 500)
    _assert_near(detection.silences[1].start_ms, 1200)  # 尖峰处被切开
    _assert_near(detection.silences[2].start_ms, 1800)


def test_short_silence_below_min_duration_is_dropped():
    samples = np.concatenate([_tone(1.0), _noise(0.2), _tone(1.0)])
    detection = detect_silences(samples, SR, min_silence_ms=300)

    assert detection.silences == ()


def test_empty_input_returns_unusable():
    detection = detect_silences(np.zeros(0, dtype=np.float32), SR)
    assert not detection.usable
    assert detection.silences == ()


def test_load_wav_reads_16bit_mono(tmp_path):
    samples = np.linspace(-0.5, 0.5, SR, dtype=np.float32)
    path = tmp_path / "tone.wav"
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SR)
        wav.writeframes((samples * 32767).astype("<i2").tobytes())

    data, sample_rate = load_wav(path)

    assert sample_rate == SR
    assert data.shape == (SR,)
    assert abs(float(data[0]) - float(samples[0])) < 1e-3

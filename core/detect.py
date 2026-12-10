"""能量 VAD：自适应噪声底 + 动态范围守卫 + 瞬态尖峰分裂。

不用 ffmpeg 的 silencedetect，因为它只有固定 dB 阈值：
底噪大的素材几乎剪不动，安静素材又会误剪。这里改成看全片分布——
噪声底取 P10，阈值 = 噪声底 + 8dB；动态范围拉不开就整片不剪（宁可少剪）。
"""

from __future__ import annotations

import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np


@dataclass(frozen=True)
class SilenceInterval:
    start_ms: int
    end_ms: int
    peak: float  # 段内最大瞬时幅度，用来区分真静音与低语/杂音

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms


@dataclass(frozen=True)
class Detection:
    """检测结果 + 判定依据，报告里要展示给用户看。"""

    silences: tuple[SilenceInterval, ...]
    noise_floor_db: float
    threshold_db: float
    dynamic_range_db: float
    usable: bool

    @property
    def total_silence_ms(self) -> int:
        return sum(s.duration_ms for s in self.silences)


def detect_silences(
    samples: np.ndarray,
    sample_rate: int,
    *,
    frame_ms: int = 20,
    margin_db: float = 8.0,
    min_silence_ms: int = 100,
    spike_peak: float = 0.1,
    floor_percentile: float = 10.0,
) -> Detection:
    """逐帧算 RMS，低于阈值的连续帧算静音。

    samples 是单声道 float32，范围 [-1, 1]。
    """
    if sample_rate <= 0:
        raise ValueError(f"采样率必须为正: {sample_rate}")
    if frame_ms <= 0:
        raise ValueError(f"帧长必须为正: {frame_ms}")

    data = np.asarray(samples, dtype=np.float32).reshape(-1)
    frame_len = max(1, int(sample_rate * frame_ms / 1000))
    frame_count = data.size // frame_len
    if frame_count == 0:
        return Detection((), -120.0, -120.0, 0.0, False)

    frames = data[: frame_count * frame_len].reshape(frame_count, frame_len)
    rms = np.sqrt(np.mean(np.square(frames, dtype=np.float64), axis=1))
    db = 20.0 * np.log10(np.maximum(rms, 1e-10))
    peaks = np.max(np.abs(frames), axis=1)

    floor_db = float(np.percentile(db, floor_percentile))
    p90_db = float(np.percentile(db, 90))
    dynamic_range = p90_db - floor_db

    # 全程说话 / 全程静音 / 恒定底噪：分布拉不开，任何阈值都不靠谱
    if dynamic_range < margin_db:
        return Detection((), _round(floor_db), _round(floor_db + margin_db), _round(dynamic_range), False)

    threshold = floor_db + margin_db
    silences: list[SilenceInterval] = []

    def frame_to_ms(index: int) -> int:
        return int(round(index * frame_len * 1000 / sample_rate))

    def append_clean(start: int, end: int) -> None:
        if end <= start:
            return
        start_ms, end_ms = frame_to_ms(start), frame_to_ms(end)
        if end_ms - start_ms < min_silence_ms:
            return
        silences.append(SilenceInterval(start_ms, end_ms, float(peaks[start:end].max())))

    def emit(start: int, end: int) -> None:
        """瞬态尖峰（碰麦、咀嚼声）把静音段切成干净子段，而不是整段废弃。"""
        sub_start = start
        for index in range(start, end):
            if peaks[index] > spike_peak:
                append_clean(sub_start, index)
                sub_start = index + 1
        append_clean(sub_start, end)

    run_start: int | None = None
    for index, value in enumerate(db):
        if value < threshold:
            if run_start is None:
                run_start = index
            continue
        if run_start is not None:
            emit(run_start, index)
            run_start = None
    if run_start is not None:
        emit(run_start, frame_count)

    return Detection(tuple(silences), _round(floor_db), _round(threshold), _round(dynamic_range), True)


def load_wav(path: str | Path) -> tuple[np.ndarray, int]:
    """读 16-bit PCM WAV，降成单声道 float32。"""
    with wave.open(str(path), "rb") as wav:
        channels = wav.getnchannels()
        sample_rate = wav.getframerate()
        sample_width = wav.getsampwidth()
        raw = wav.readframes(wav.getnframes())

    if sample_width != 2:
        raise ValueError(f"只支持 16-bit PCM WAV，当前是 {sample_width * 8}-bit，请先转码")

    data = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    return data, sample_rate


def _round(value: float) -> float:
    return round(float(value), 1)

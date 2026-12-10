"""无 ffmpeg 的端到端演示：合成一段口播式音频 → 检测停顿 → 建议 → EDL。

先跑通纯逻辑，再接真实素材与 FFmpeg 渲染。

    python demo.py
"""

import json

import numpy as np

from core.detect import detect_silences
from core.plan import ACCEPTED, format_report, mark_state, propose_cuts, to_edit_list

SR = 16000

# (时长秒, 是否说话)；第 5 段只有 250ms，应被 min_gap 忽略
TAKE = [
    (0.80, False),
    (1.40, True),
    (1.60, False),
    (1.10, True),
    (0.25, False),
    (1.30, True),
    (2.20, False),
    (1.00, True),
    (0.90, False),
]


def build_take(sample_rate: int = SR) -> np.ndarray:
    rng = np.random.default_rng(11)
    parts: list[np.ndarray] = []
    for duration_s, is_speech in TAKE:
        count = int(duration_s * sample_rate)
        if not is_speech:
            parts.append(rng.normal(0, 0.0015, count).astype(np.float32))
            continue
        time = np.arange(count) / sample_rate
        tone = np.sin(2 * np.pi * 185 * time) + 0.6 * np.sin(2 * np.pi * 370 * time)
        tone = tone + rng.normal(0, 0.02, count)
        attack = min(int(0.01 * sample_rate), count // 2)
        envelope = np.ones(count)
        envelope[:attack] = np.linspace(0, 1, attack)
        envelope[-attack:] = np.linspace(1, 0, attack)
        parts.append((0.35 * tone * envelope).astype(np.float32))
    return np.concatenate(parts)


def main() -> None:
    samples = build_take()
    source_ms = int(round(samples.size * 1000 / SR))

    detection = detect_silences(samples, SR)
    suggestions = propose_cuts(detection.silences, source_ms)
    # 演示里全收；真实使用中这一步由人工逐条确认
    reviewed = mark_state(suggestions, ACCEPTED)
    edits = to_edit_list(reviewed)

    print(f"合成素材：{source_ms / 1000:.2f}s · {SR}Hz · {samples.size} 采样")
    print()
    print(format_report(source_ms, reviewed, detection))
    print()
    print("--- EDL ---")
    print(json.dumps(edits.to_dict(source_ms), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

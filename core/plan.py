"""停顿分析：静音区间 → 可审阅的剪辑建议。

纯函数，不碰音频也不碰文件：输入静音区间，输出建议，方便直接单测。

参数体系来自「听感」而不是「信号」：
零间隙硬拼是禁令，切口必须留最小停顿 + 词边界 padding，否则一定像机器人。
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Sequence

from .detect import Detection, SilenceInterval
from .edl import EditList, Span

PROPOSED = "proposed"
ACCEPTED = "accepted"
REJECTED = "rejected"


@dataclass(frozen=True)
class TightenParams:
    """紧凑度参数。intensity 0（松）…1（紧），只缩放「保留多少停顿」。"""

    intensity: float = 0.5
    min_gap_ms: int = 300          # 短于这个的停顿不剪，留给节奏
    word_padding_ms: int = 50      # 词边界外扩，绝不在元音中间切
    mid_cut_worth_ms: int = 120    # 剪了听不出来的，不出建议
    mid_keep_ms: int = 150         # 句中最小停顿保留（intensity=0）
    end_keep_ms: int = 250         # 开场/收尾最小停顿保留（intensity=0）
    floor_keep_ms: int = 80        # 再紧也不低于这个，否则机器人感
    max_silence_peak: float = 0.1  # 峰值超过它视为低语/杂音，跳过

    def __post_init__(self) -> None:
        if not 0 <= self.intensity <= 1:
            raise ValueError(f"intensity 必须在 0…1 之间: {self.intensity}")

    @property
    def mid_keep(self) -> int:
        return round(self.mid_keep_ms + (self.floor_keep_ms - self.mid_keep_ms) * self.intensity)

    @property
    def end_keep(self) -> int:
        return round(self.end_keep_ms + (self.floor_keep_ms - self.end_keep_ms) * self.intensity)


@dataclass(frozen=True)
class EditSuggestion:
    """建议不是剪辑：接受之后才并进 EditList。"""

    id: str
    cut: Span
    original_gap: Span
    state: str = PROPOSED

    def with_state(self, state: str) -> "EditSuggestion":
        return replace(self, state=state)


def propose_cuts(
    silences: Sequence[SilenceInterval],
    source_duration_ms: int,
    params: TightenParams | None = None,
    rejected: Sequence[Span] = (),
) -> list[EditSuggestion]:
    """把静音区间换成切口建议。rejected 用来避免「拒绝过的又冒出来」。"""
    params = params or TightenParams()
    suggestions: list[EditSuggestion] = []

    for silence in silences:
        if silence.peak > params.max_silence_peak:
            continue  # 低语/底噪，宁可少剪
        gap = Span(silence.start_ms, silence.end_ms)
        if gap.duration_ms < params.min_gap_ms:
            continue
        if any(gap.overlaps(previous) for previous in rejected):
            continue

        leading = gap.start_ms <= params.word_padding_ms
        trailing = gap.end_ms >= source_duration_ms - params.word_padding_ms
        cut = _cut_inside(gap, leading, trailing, params)
        if cut is None:
            continue
        suggestions.append(
            EditSuggestion(id=f"pause-{cut.start_ms}-{cut.end_ms}", cut=cut, original_gap=gap)
        )

    return suggestions


def _cut_inside(
    gap: Span, leading: bool, trailing: bool, params: TightenParams
) -> Span | None:
    """在停顿内部成形切口：两侧各留一点，中间切掉。"""
    edge_keep = max(params.end_keep, params.word_padding_ms)
    if leading:
        left_keep, right_keep = 0, edge_keep      # 开场空场：保住第一个字
    elif trailing:
        left_keep, right_keep = edge_keep, 0      # 收尾空场：留住最后一口气
    else:
        left_keep, right_keep = params.word_padding_ms, params.mid_keep

    start = gap.start_ms + left_keep
    end = gap.end_ms - right_keep
    if end <= start or end - start < params.mid_cut_worth_ms:
        return None
    return Span(start, end)


def mark_state(
    suggestions: Sequence[EditSuggestion], state: str, ids: Sequence[str] | None = None
) -> list[EditSuggestion]:
    """审阅动作。ids 为空表示全选。"""
    chosen = None if ids is None else set(ids)
    return [
        item.with_state(state) if (chosen is None or item.id in chosen) else item
        for item in suggestions
    ]


def to_edit_list(suggestions: Sequence[EditSuggestion]) -> EditList:
    """只有 accepted 的切口进 EditList，归并由 EditList.add 负责。"""
    edits = EditList()
    for item in suggestions:
        if item.state == ACCEPTED:
            edits.add(item.cut)
    return edits


def format_report(
    source_duration_ms: int,
    suggestions: Sequence[EditSuggestion],
    detection: Detection | None = None,
) -> str:
    edits = to_edit_list(suggestions)
    output_ms = edits.output_duration_ms(source_duration_ms)
    ratio = edits.removed_ms / source_duration_ms if source_duration_ms else 0.0
    accepted = sum(1 for item in suggestions if item.state == ACCEPTED)

    lines = [
        f"源片 {_fmt_time(source_duration_ms)} → 成片 {_fmt_time(output_ms)}"
        f"（剪掉 {edits.removed_ms / 1000:.1f}s，{ratio:.1%}）"
    ]
    if detection is not None:
        verdict = "" if detection.usable else "（动态范围不足，整片不剪）"
        lines.append(
            f"噪声底 {detection.noise_floor_db:.1f}dB · 阈值 {detection.threshold_db:.1f}dB"
            f" · 动态范围 {detection.dynamic_range_db:.1f}dB{verdict}"
        )
        lines.append(
            f"停顿 {len(detection.silences)} 处 → 建议 {len(suggestions)} 条 · 已接受 {accepted} 条"
        )
    else:
        lines.append(f"建议 {len(suggestions)} 条 · 已接受 {accepted} 条")
    for index, item in enumerate(suggestions, 1):
        lines.append(
            f"  #{index} {_fmt_time(item.cut.start_ms)} → {_fmt_time(item.cut.end_ms)}"
            f"  删 {item.cut.duration_ms / 1000:.1f}s  [{item.state}]"
        )
    return "\n".join(lines)


def _fmt_time(ms: int) -> str:
    total = max(0, ms) / 1000
    minutes, seconds = divmod(total, 60)
    return f"{int(minutes)}:{seconds:04.1f}"

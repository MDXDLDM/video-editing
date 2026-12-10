"""剪辑状态模型。

EditList 是剪辑状态的唯一真相源：源文件只读，一次剪辑只是往 cuts 里加区间。
UI / 预览 / 导出都只从它派生，绝不自持第二份区间。

时间一律用整数毫秒。秒只出现在展示层，避免浮点累积把切点带偏。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True, order=True)
class Span:
    """源时间轴上的半开区间 [start_ms, end_ms)。"""

    start_ms: int
    end_ms: int

    def __post_init__(self) -> None:
        if self.start_ms < 0:
            raise ValueError(f"起点不能为负: {self.start_ms}")
        if self.end_ms <= self.start_ms:
            raise ValueError(f"区间长度必须为正: {self.start_ms} -> {self.end_ms}")

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms

    def overlaps(self, other: "Span") -> bool:
        """首尾相接也算相交，方便归并成连续区间。"""
        return self.start_ms <= other.end_ms and other.start_ms <= self.end_ms

    def intersect(self, other: "Span") -> "Span | None":
        """严格相交（相接不算），用于把一个区间切成两半。"""
        start = max(self.start_ms, other.start_ms)
        end = min(self.end_ms, other.end_ms)
        return Span(start, end) if end > start else None


class EditList:
    """要删掉的区间集合，始终有序且互不重叠。"""

    def __init__(self, cuts: Iterable[Span] = ()) -> None:
        self._cuts: list[Span] = []
        for cut in cuts:
            self.add(cut)

    @property
    def cuts(self) -> tuple[Span, ...]:
        return tuple(self._cuts)

    def add(self, cut: Span) -> None:
        """唯一写入口：插入后与既有 cuts 归并（重叠或相接都并成一段）。"""
        merged = cut
        rest: list[Span] = []
        for existing in self._cuts:
            if existing.overlaps(merged):
                merged = Span(
                    min(existing.start_ms, merged.start_ms),
                    max(existing.end_ms, merged.end_ms),
                )
            else:
                rest.append(existing)
        rest.append(merged)
        self._cuts = sorted(rest)

    def remove(self, span: Span) -> None:
        """撤销某个区间的剪切：裁掉或切分与之相交的 cuts。"""
        result: list[Span] = []
        for cut in self._cuts:
            hit = cut.intersect(span)
            if hit is None:
                result.append(cut)
                continue
            if hit.start_ms > cut.start_ms:
                result.append(Span(cut.start_ms, hit.start_ms))
            if hit.end_ms < cut.end_ms:
                result.append(Span(hit.end_ms, cut.end_ms))
        self._cuts = result

    @property
    def removed_ms(self) -> int:
        return sum(cut.duration_ms for cut in self._cuts)

    def output_duration_ms(self, source_duration_ms: int) -> int:
        return max(0, source_duration_ms - self.removed_ms)

    def keep_segments(self, source_duration_ms: int) -> list[Span]:
        """派生：要保留的区间，渲染与预览都消费它。"""
        segments: list[Span] = []
        cursor = 0
        for cut in self._cuts:
            if cursor < cut.start_ms:
                segments.append(Span(cursor, cut.start_ms))
            cursor = max(cursor, cut.end_ms)
        if cursor < source_duration_ms:
            segments.append(Span(cursor, source_duration_ms))
        return segments

    def output_time(self, source_ms: int) -> int:
        """源轴 → 成片轴（扣掉 cuts 前缀和）。字幕重定时用这个。"""
        removed = 0
        for cut in self._cuts:
            if cut.end_ms <= source_ms:
                removed += cut.duration_ms
            elif cut.start_ms < source_ms:
                removed += source_ms - cut.start_ms
            else:
                break
        return source_ms - removed

    def source_time(self, output_ms: int, source_duration_ms: int) -> int:
        """成片轴 → 源轴。播放头定位用这个。"""
        remaining = output_ms
        for segment in self.keep_segments(source_duration_ms):
            if remaining < segment.duration_ms:
                return segment.start_ms + remaining
            remaining -= segment.duration_ms
        return source_duration_ms

    def to_dict(self, source_duration_ms: int) -> dict:
        return {
            "version": 1,
            "source_duration_ms": int(source_duration_ms),
            "cuts": [{"start_ms": c.start_ms, "end_ms": c.end_ms} for c in self._cuts],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "EditList":
        return cls(
            Span(int(item["start_ms"]), int(item["end_ms"]))
            for item in data.get("cuts", [])
        )

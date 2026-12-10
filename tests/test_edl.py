import pytest

from core.edl import EditList, Span


def test_add_merges_overlapping_and_adjacent():
    edits = EditList()
    edits.add(Span(1000, 2000))
    edits.add(Span(2000, 2500))  # 首尾相接也算相交
    edits.add(Span(1500, 1800))  # 被完全包含，不应改变结果
    assert edits.cuts == (Span(1000, 2500),)


def test_add_keeps_disjoint_cuts_sorted():
    edits = EditList([Span(3000, 3500), Span(100, 200)])
    assert [cut.start_ms for cut in edits.cuts] == [100, 3000]


def test_remove_splits_existing_cut():
    edits = EditList([Span(1000, 3000)])
    edits.remove(Span(1500, 2000))
    assert edits.cuts == (Span(1000, 1500), Span(2000, 3000))


def test_remove_ignores_disjoint_span():
    edits = EditList([Span(1000, 2000)])
    edits.remove(Span(2500, 3000))
    assert edits.cuts == (Span(1000, 2000),)


def test_keep_segments_derives_from_cuts():
    edits = EditList([Span(1000, 2000)])
    assert edits.keep_segments(3000) == [Span(0, 1000), Span(2000, 3000)]


def test_keep_segments_without_cuts():
    assert EditList().keep_segments(3000) == [Span(0, 3000)]


def test_removed_and_output_duration():
    edits = EditList([Span(1000, 2000), Span(4000, 4500)])
    assert edits.removed_ms == 1500
    assert edits.output_duration_ms(5000) == 3500


def test_output_time_maps_into_removed_gap():
    edits = EditList([Span(1000, 2000), Span(4000, 4500)])
    assert edits.output_time(0) == 0
    assert edits.output_time(1000) == 1000
    assert edits.output_time(1500) == 1000  # 被剪区间内的点贴到剪切点
    assert edits.output_time(3000) == 2000
    assert edits.output_time(5000) == 3500


def test_source_time_round_trip():
    edits = EditList([Span(1000, 2000), Span(4000, 4500)])
    assert edits.source_time(1500, 5000) == 2500
    assert edits.source_time(3500, 5000) == 5000
    assert edits.source_time(edits.output_time(3000), 5000) == 3000


def test_dict_round_trip():
    edits = EditList([Span(1000, 2000), Span(4000, 4500)])
    doc = edits.to_dict(5000)
    assert doc["version"] == 1
    assert doc["source_duration_ms"] == 5000
    assert doc["cuts"] == [
        {"start_ms": 1000, "end_ms": 2000},
        {"start_ms": 4000, "end_ms": 4500},
    ]
    assert EditList.from_dict(doc).cuts == edits.cuts


@pytest.mark.parametrize("start,end", [(-1, 500), (500, 500), (800, 300)])
def test_span_rejects_invalid_ranges(start, end):
    with pytest.raises(ValueError):
        Span(start, end)

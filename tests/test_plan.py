from core.detect import SilenceInterval
from core.edl import Span
from core.plan import (
    ACCEPTED,
    PROPOSED,
    EditSuggestion,
    TightenParams,
    format_report,
    mark_state,
    propose_cuts,
    to_edit_list,
)

SOURCE_MS = 10000


def silence(start_ms: int, end_ms: int, peak: float = 0.01) -> SilenceInterval:
    return SilenceInterval(start_ms, end_ms, peak)


def test_mid_sentence_pause_keeps_breathing_room():
    suggestions = propose_cuts([silence(2000, 4000)], SOURCE_MS)

    assert len(suggestions) == 1
    assert suggestions[0].cut == Span(2050, 3885)  # 左留 50ms padding，右留 115ms 停顿
    assert suggestions[0].original_gap == Span(2000, 4000)
    assert suggestions[0].state == PROPOSED


def test_gap_shorter_than_threshold_is_ignored():
    assert propose_cuts([silence(2000, 2200)], SOURCE_MS) == []


def test_low_level_silence_is_skipped():
    assert propose_cuts([silence(2000, 4000, peak=0.3)], SOURCE_MS) == []


def test_leading_and_trailing_silence_keep_the_edges():
    suggestions = propose_cuts([silence(0, 800), silence(9200, 10000)], SOURCE_MS)

    assert len(suggestions) == 2
    assert suggestions[0].cut == Span(0, 635)        # 开场：保住第一个字
    assert suggestions[1].cut == Span(9365, 10000)   # 收尾：留住最后一口气


def test_intensity_scales_breathing_room():
    tight = propose_cuts([silence(2000, 4000)], SOURCE_MS, TightenParams(intensity=1.0))[0]
    loose = propose_cuts([silence(2000, 4000)], SOURCE_MS, TightenParams(intensity=0.0))[0]

    assert tight.cut == Span(2050, 3920)  # 句中只留 80ms
    assert loose.cut == Span(2050, 3850)  # 句中留 150ms


def test_cut_below_worth_is_dropped():
    params = TightenParams(intensity=1.0, mid_keep_ms=200, floor_keep_ms=200)
    assert propose_cuts([silence(2000, 2320)], SOURCE_MS, params) == []


def test_rejected_gap_is_not_proposed_again():
    assert propose_cuts([silence(2000, 4000)], SOURCE_MS, rejected=[Span(1900, 2100)]) == []


def test_mark_state_and_to_edit_list():
    suggestions = propose_cuts([silence(2000, 4000), silence(5000, 7000)], SOURCE_MS)
    accepted = mark_state(suggestions, ACCEPTED, ids=[suggestions[0].id])

    assert [item.state for item in accepted] == [ACCEPTED, PROPOSED]
    assert to_edit_list(accepted).cuts == (suggestions[0].cut,)


def test_to_edit_list_merges_adjacent_cuts():
    edits = to_edit_list(
        [
            EditSuggestion("a", Span(1000, 2000), Span(900, 2100), ACCEPTED),
            EditSuggestion("b", Span(2000, 2500), Span(1900, 2600), ACCEPTED),
        ]
    )
    assert edits.cuts == (Span(1000, 2500),)


def test_format_report_reads_accepted_state():
    suggestions = mark_state(propose_cuts([silence(2000, 4000)], SOURCE_MS), ACCEPTED)
    report = format_report(SOURCE_MS, suggestions)

    assert "源片 0:10.0 → 成片 0:08.2" in report
    assert "剪掉 1.8s" in report
    assert "已接受 1 条" in report

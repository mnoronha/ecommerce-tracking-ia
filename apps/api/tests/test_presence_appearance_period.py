from datetime import date

from app.services.noro_presence.appearance_period import (
    compare_appearance_periods,
    summarize_appearance_period,
)


def _period(*counts):
    rows = [
        {"date": f"2026-12-{day:02d}", "prompt_id": str(i), "platform": "chatgpt",
         "own_brand_mentioned": i < mentioned}
        for day, (mentioned, total) in enumerate(counts, 1)
        for i in range(total)
    ]
    return summarize_appearance_period(rows, date(2026, 12, 1), date(2026, 12, 30))


def test_average_weights_rounds_equally_even_with_different_sizes():
    summary, _, _ = _period((1, 1), (0, 9))
    assert summary["average"] == 0.5
    assert (summary["minimum"], summary["maximum"]) == (0.0, 1.0)


def test_comparison_requires_consistent_coverage_and_signal_above_observed_range():
    baseline = _period((2, 10), (4, 10))
    assert compare_appearance_periods(_period((4, 10), (6, 10)), baseline) == "within_variation"
    assert compare_appearance_periods(_period((7, 10), (8, 10)), baseline) == "improved"
    assert compare_appearance_periods(baseline, _period((7, 10), (8, 10))) == "declined"
    assert compare_appearance_periods(_period((8, 10)), baseline) == "insufficient_data"
    assert compare_appearance_periods(_period((2, 10), (4, 8)), baseline) == "incomparable"

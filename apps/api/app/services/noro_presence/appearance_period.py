"""Aggregate each collection date as one observation, with equal weight."""

from collections import defaultdict
from datetime import date
from fractions import Fraction
from typing import Any

RoundSummary = tuple[dict[str, Any], list[Fraction], set[frozenset[tuple[str, str]]]]


def summarize_appearance_period(rows: list[dict], start: date, end: date) -> RoundSummary:
    rounds: dict[str, dict[tuple[str, str], bool]] = defaultdict(dict)
    for row in rows:
        day = row.get("date")
        if day and start.isoformat() <= day <= end.isoformat():
            rounds[day][(row["prompt_id"], row["platform"])] = row["own_brand_mentioned"]

    samples = [
        {"date": day, "mentioned": sum(answers.values()), "total": len(answers)}
        for day, answers in sorted(rounds.items())
    ]
    rates = [Fraction(sample["mentioned"], sample["total"]) for sample in samples]
    average = sum(rates) / len(rates) if rates else None
    cohorts = {frozenset(answers) for answers in rounds.values()}
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "rounds": samples,
        "average": float(average) if average is not None else None,
        "minimum": float(min(rates)) if rates else None,
        "maximum": float(max(rates)) if rates else None,
    }, rates, cohorts


def compare_appearance_periods(current: RoundSummary, previous: RoundSummary) -> str:
    _, current_rates, current_cohorts = current
    _, previous_rates, previous_cohorts = previous
    if min(len(current_rates), len(previous_rates)) < 2:
        return "insufficient_data"
    if len(current_cohorts) != 1 or current_cohorts != previous_cohorts:
        return "incomparable"
    variation = max(max(rates) - min(rates) for rates in (current_rates, previous_rates))
    change = sum(current_rates) / len(current_rates) - sum(previous_rates) / len(previous_rates)
    if abs(change) <= variation:
        return "within_variation"
    return "improved" if change > 0 else "declined"

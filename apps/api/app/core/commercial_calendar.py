"""
Configurable Commercial Calendar for Revenue Variance Diagnosis.

Detects Brazilian retail / seasonal commercial dates overlapping either the
baseline or current comparison window so the Revenue Variance UI can:
  1. Warn clearly when a direct period-over-period drop/spike is distorted by a
     commercial event (e.g. Black Friday, Cyber Monday, Natal, Dia das Mães).
  2. Propose clean alternative baselines:
     - `pre_event`: `n` days immediately preceding the commercial event window.
     - `yoy`: same calendar dates in the previous year (leap-year safe).

Configuration layers (merged deterministically, no DB migration required):
  1. Built-in Brazilian retail calendar (`default_brazil_events(year)`).
  2. Optional global environment variables:
     - `COMMERCIAL_CALENDAR_EXTRA_EVENTS` (JSON list of `{id, name, start, end, impact?}`)
     - `COMMERCIAL_CALENDAR_DISABLED_IDS` (JSON list or comma-separated event IDs)
  3. Optional per-client overrides in `core_client_truth.client_truth`:
     - `commercial_calendar_events` (list of `{id, name, start, end, impact?}`)
     - `commercial_calendar_disabled_ids` (list of event IDs to mute)
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Iterable, Optional

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CommercialEvent:
    id: str
    name: str
    start: date
    end: date
    impact: str = "peak"  # "peak" | "holiday"
    source: str = "default"  # "default" | "env" | "client_truth"


def _easter_sunday(year: int) -> date:
    """Anonymous Gregorian algorithm (Meeus/Jones/Butcher) for Easter Sunday."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def _nth_weekday_of_month(year: int, month: int, weekday: int, n: int) -> date:
    """Return the n-th occurrence (1-indexed) of `weekday` (0=Mon..6=Sun) in month."""
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + 7 * (n - 1))


def default_brazil_events(year: int) -> list[CommercialEvent]:
    """Built-in Brazilian retail commercial calendar for a given year."""
    easter = _easter_sunday(year)
    mothers_day = _nth_weekday_of_month(year, 5, weekday=6, n=2)   # 2nd Sunday of May
    fathers_day = _nth_weekday_of_month(year, 8, weekday=6, n=2)   # 2nd Sunday of August
    black_friday = _nth_weekday_of_month(year, 11, weekday=4, n=4)  # 4th Friday of November
    cyber_monday = black_friday + timedelta(days=3)

    return [
        CommercialEvent(
            id="ano_novo",
            name="Ano Novo",
            start=date(year, 1, 1),
            end=date(year, 1, 1),
            impact="holiday",
        ),
        CommercialEvent(
            id="liquidacao_janeiro",
            name="Liquidação de Janeiro",
            start=date(year, 1, 5),
            end=date(year, 1, 20),
            impact="peak",
        ),
        CommercialEvent(
            id="dia_do_consumidor",
            name="Dia do Consumidor",
            start=date(year, 3, 15),
            end=date(year, 3, 15),
            impact="peak",
        ),
        CommercialEvent(
            id="pascoa",
            name="Páscoa",
            start=easter - timedelta(days=2),
            end=easter,
            impact="peak",
        ),
        CommercialEvent(
            id="dia_das_maes",
            name="Dia das Mães",
            start=mothers_day - timedelta(days=2),
            end=mothers_day,
            impact="peak",
        ),
        CommercialEvent(
            id="dia_dos_namorados",
            name="Dia dos Namorados",
            start=date(year, 6, 10),
            end=date(year, 6, 12),
            impact="peak",
        ),
        CommercialEvent(
            id="dia_dos_pais",
            name="Dia dos Pais",
            start=fathers_day - timedelta(days=2),
            end=fathers_day,
            impact="peak",
        ),
        CommercialEvent(
            id="semana_do_brasil",
            name="Semana do Brasil",
            start=date(year, 9, 6),
            end=date(year, 9, 15),
            impact="peak",
        ),
        CommercialEvent(
            id="dia_das_criancas",
            name="Dia das Crianças",
            start=date(year, 10, 10),
            end=date(year, 10, 12),
            impact="peak",
        ),
        CommercialEvent(
            id="black_friday",
            name="Black Friday",
            start=black_friday - timedelta(days=1),
            end=black_friday + timedelta(days=2),
            impact="peak",
        ),
        CommercialEvent(
            id="cyber_monday",
            name="Cyber Monday",
            start=cyber_monday,
            end=cyber_monday,
            impact="peak",
        ),
        CommercialEvent(
            id="natal",
            name="Natal",
            start=date(year, 12, 18),
            end=date(year, 12, 25),
            impact="peak",
        ),
        CommercialEvent(
            id="vespera_ano_novo",
            name="Véspera de Ano Novo",
            start=date(year, 12, 31),
            end=date(year, 12, 31),
            impact="holiday",
        ),
    ]


def _parse_custom_events(raw: Any, source: str) -> list[CommercialEvent]:
    if not isinstance(raw, list):
        return []
    parsed: list[CommercialEvent] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        ev_id = str(item.get("id") or "").strip()
        name = str(item.get("name") or "").strip()
        s_raw = item.get("start")
        e_raw = item.get("end") or s_raw
        if not ev_id or not name or not s_raw:
            continue
        try:
            s_dt = s_raw if isinstance(s_raw, date) else date.fromisoformat(str(s_raw)[:10])
            e_dt = e_raw if isinstance(e_raw, date) else date.fromisoformat(str(e_raw)[:10])
        except ValueError:
            continue
        if e_dt < s_dt:
            s_dt, e_dt = e_dt, s_dt
        impact = str(item.get("impact") or "peak").strip().lower()
        if impact not in ("peak", "holiday"):
            impact = "peak"
        parsed.append(CommercialEvent(id=ev_id, name=name, start=s_dt, end=e_dt, impact=impact, source=source))
    return parsed


def _load_env_calendar_overrides() -> tuple[list[CommercialEvent], set[str]]:
    extra_events: list[CommercialEvent] = []
    disabled_ids: set[str] = set()

    raw_extra = os.environ.get("COMMERCIAL_CALENDAR_EXTRA_EVENTS", "").strip()
    if raw_extra:
        try:
            extra_events = _parse_custom_events(json.loads(raw_extra), source="env")
        except Exception as exc:
            logger.warning("Ignoring invalid COMMERCIAL_CALENDAR_EXTRA_EVENTS: %s", exc)

    raw_disabled = os.environ.get("COMMERCIAL_CALENDAR_DISABLED_IDS", "").strip()
    if raw_disabled:
        try:
            if raw_disabled.startswith("["):
                arr = json.loads(raw_disabled)
                if isinstance(arr, list):
                    disabled_ids = {str(x).strip() for x in arr if str(x).strip()}
            else:
                disabled_ids = {x.strip() for x in raw_disabled.split(",") if x.strip()}
        except Exception as exc:
            logger.warning("Ignoring invalid COMMERCIAL_CALENDAR_DISABLED_IDS: %s", exc)

    return extra_events, disabled_ids


def events_for_range(
    start: date,
    end: date,
    *,
    extra_events: Optional[list[dict[str, Any]]] = None,
    disabled_ids: Optional[Iterable[str]] = None,
    include_env: bool = True,
) -> list[CommercialEvent]:
    """Return all configured commercial events across years spanned by `[start, end]`."""
    years = range(start.year, end.year + 1)
    by_key: dict[tuple[str, int], CommercialEvent] = {}

    for yr in years:
        for ev in default_brazil_events(yr):
            by_key[(ev.id, yr)] = ev

    disabled: set[str] = {str(x).strip() for x in (disabled_ids or []) if str(x).strip()}

    if include_env:
        env_extras, env_disabled = _load_env_calendar_overrides()
        disabled |= env_disabled
        for ev in env_extras:
            by_key[(ev.id, ev.start.year)] = ev

    for ev in _parse_custom_events(extra_events or [], source="client_truth"):
        by_key[(ev.id, ev.start.year)] = ev

    events = [ev for ev in by_key.values() if ev.id not in disabled]
    events.sort(key=lambda e: (e.start, e.end, e.id))
    return events


def detect_commercial_events(
    start: date,
    end: date,
    *,
    extra_events: Optional[list[dict[str, Any]]] = None,
    disabled_ids: Optional[Iterable[str]] = None,
    include_env: bool = True,
) -> list[dict[str, Any]]:
    """Detect all commercial events overlapping `[start, end]` (inclusive)."""
    if end < start:
        return []
    hits: list[dict[str, Any]] = []
    for ev in events_for_range(
        start,
        end,
        extra_events=extra_events,
        disabled_ids=disabled_ids,
        include_env=include_env,
    ):
        if ev.start <= end and ev.end >= start:
            hits.append({
                "id": ev.id,
                "name": ev.name,
                "start": ev.start.isoformat(),
                "end": ev.end.isoformat(),
                "overlap_start": max(ev.start, start).isoformat(),
                "overlap_end": min(ev.end, end).isoformat(),
                "impact": ev.impact,
                "source": ev.source,
            })
    return hits


def _join_pt_names(events: list[dict[str, Any]]) -> str:
    seen: list[str] = []
    for ev in events:
        name = str(ev.get("name") or "").strip()
        if name and name not in seen:
            seen.append(name)
    if not seen:
        return ""
    if len(seen) == 1:
        return seen[0]
    if len(seen) == 2:
        return f"{seen[0]} e {seen[1]}"
    return f"{', '.join(seen[:-1])} e {seen[-1]}"


def build_commercial_calendar_warning(
    baseline_events: list[dict[str, Any]],
    current_events: list[dict[str, Any]],
) -> Optional[str]:
    """Build a concise Portuguese warning when commercial dates distort the comparison."""
    base_str = _join_pt_names(baseline_events)
    curr_str = _join_pt_names(current_events)

    if base_str and curr_str:
        return (
            f"Período base inclui {base_str} e período atual inclui {curr_str}; "
            "comparação direta afetada por datas comerciais."
        )
    if base_str:
        return f"Período base inclui {base_str}; queda esperada na comparação direta."
    if curr_str:
        return f"Período atual inclui {curr_str}; variação sazonal esperada na comparação direta."
    return None


def compute_pre_event_baseline(
    curr_start: date,
    curr_end: date,
    baseline_events: list[dict[str, Any]],
) -> Optional[tuple[date, date]]:
    """Return the `n`-day baseline immediately preceding the earliest commercial event.

    Example: current = 2026-12-04..2026-12-10 (7d), baseline = 2026-11-27..2026-12-03
    hits Black Friday (2026-11-26..2026-11-29) & Cyber Monday (2026-11-30) ->
    returns 2026-11-19..2026-11-25 (the 7 days immediately before Black Friday).
    """
    if not baseline_events:
        return None
    starts: list[date] = []
    for ev in baseline_events:
        raw = ev.get("start")
        if raw:
            try:
                starts.append(date.fromisoformat(str(raw)[:10]))
            except ValueError:
                pass
    if not starts:
        return None
    n = (curr_end - curr_start).days + 1
    earliest_event_start = min(starts)
    pre_end = earliest_event_start - timedelta(days=1)
    pre_start = pre_end - timedelta(days=n - 1)
    return pre_start, pre_end


def _subtract_one_year(d: date) -> date:
    try:
        return d.replace(year=d.year - 1)
    except ValueError:
        # Feb 29 -> Feb 28 in non-leap year
        return date(d.year - 1, d.month, 28)


def compute_yoy_baseline(curr_start: date, curr_end: date) -> tuple[date, date]:
    """Return the same calendar dates in the previous year (leap-year safe)."""
    return _subtract_one_year(curr_start), _subtract_one_year(curr_end)

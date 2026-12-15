from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from unittest.mock import MagicMock

from app.core.canonical_weekly_scheduler import _load_weekly_value
from app.services import ai_visibility_collector as collector


@pytest.mark.parametrize(
    ("prompt_count", "balance", "error"),
    [(50, "5", "weekly_batch_budget_exceeded"), (10, "0.1", "weekly_batch_insufficient_balance")],
)
def test_weekly_fails_before_submitting_any_work(monkeypatch, prompt_count, balance, error):
    monkeypatch.setattr(collector, "get_supabase", object)
    monkeypatch.setattr(collector, "paginate_query", lambda _: [{"client_id": str(i)} for i in range(3)])
    monkeypatch.setattr(collector, "_get_active_prompts", lambda _: [None] * prompt_count)
    monkeypatch.setattr(collector.DataForSEOClient, "__init__", lambda _: None)
    monkeypatch.setattr(collector.DataForSEOClient, "get_user_balance", lambda _: Decimal(balance))
    collect = MagicMock()
    monkeypatch.setattr(collector, "collect_layer1_for_client", collect)
    assert collector.run_weekly_for_all_clients()["errors"] == [error]
    collect.assert_not_called()


@pytest.mark.parametrize(("balance", "warns"), [("1.6159", True), ("1.616", False)])
def test_weekly_warns_below_four_batches_without_blocking_collection(monkeypatch, balance, warns):
    monkeypatch.setattr(collector, "get_supabase", object)
    monkeypatch.setattr(collector, "paginate_query", lambda _: [{"client_id": str(i)} for i in range(4)])
    monkeypatch.setattr(collector, "_get_active_prompts", lambda _: [None] * 10)
    monkeypatch.setattr(collector.DataForSEOClient, "__init__", lambda _: None)
    monkeypatch.setattr(collector.DataForSEOClient, "get_user_balance", lambda _: Decimal(balance))
    collect = MagicMock(return_value={"processed": 40, "cost_usd": "0.101"})
    monkeypatch.setattr(collector, "collect_layer1_for_client", collect)
    result = collector.run_weekly_for_all_clients()
    assert bool(result["warnings"]) is warns
    assert result["errors"] == []
    assert collect.call_count == 4


def test_weekly_value_disabled_does_not_read_evidence():
    sb = MagicMock()
    sb.table.return_value.select.return_value.eq.return_value.limit.return_value.execute.return_value = (
        SimpleNamespace(data=[{"enabled": False}])
    )
    assert _load_weekly_value(sb, "client", date(2026, 12, 7), date(2026, 12, 13)) is None
    sb.table.assert_called_once_with("client_weekly_value_settings")

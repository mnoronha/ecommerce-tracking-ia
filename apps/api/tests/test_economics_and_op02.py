"""Isolated unit tests for client minimum economics and OP-02 margin integration."""

import importlib
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from app.core.command_center import load_command_center_view, normalize_action_queue_item
from app.core.economics import apply_margin_to_op02, compute_break_even_roas, get_client_economics


def test_break_even_roas_computation():
    assert compute_break_even_roas(25) == 4.0
    assert compute_break_even_roas(30) == 3.33
    assert compute_break_even_roas(40) == 2.5
    assert compute_break_even_roas(None) is None
    assert compute_break_even_roas(0) is None
    assert compute_break_even_roas(-10) is None
    assert compute_break_even_roas(150) is None

    econ = get_client_economics({"economics_avg_margin_pct": 25})
    assert econ == {"avg_margin_pct": 25.0, "break_even_roas": 4.0, "configured": True}
    assert get_client_economics({}) == {"avg_margin_pct": None, "break_even_roas": None, "configured": False}


def test_op02_uses_break_even_roas_when_margin_configured():
    raw_op02 = {
        "product_title": "Tênis Kill Bill",
        "spend_brl": 500.0,
        "roas": 1.0,  # revenue = 500
        "account_roas": 8.0,
        "trigger_roas": 3.2,
        "estimated_impact_brl": 343.75,
    }
    # Without margin: preserves account_roas_40pct
    no_margin = apply_margin_to_op02(raw_op02, None)
    assert no_margin["target_roas_source"] == "account_roas_40pct"
    assert no_margin["estimated_impact_brl"] == 343.75

    # With 25% margin -> break_even_roas = 4.0 -> impact = 500 - (500 / 4.0) = 375.00
    with_margin = apply_margin_to_op02(raw_op02, 25.0)
    assert with_margin["target_roas_source"] == "client_margin"
    assert with_margin["break_even_roas"] == 4.0
    assert with_margin["trigger_roas"] == 4.0
    assert with_margin["below_break_even"] is True
    assert with_margin["estimated_impact_brl"] == 375.0

    # Command Center integrates client_truth economics into OP-02 queue items
    queue_row = {
        "action_key": "shopify_product:99",
        "subject_type": "shopify_product",
        "subject_id": "99",
        "state": "PENDING_REVIEW",
        "evidence": {"rules": {"OP-02": raw_op02}},
    }
    norm = normalize_action_queue_item(queue_row, avg_margin_pct=25.0)
    assert norm["impact_brl"] == 375.0

    with patch("app.core.command_center.paginate_query", side_effect=[[], [], [], [], [queue_row]]):
        view = load_command_center_view(
            "lk-uuid",
            "lk-sneakers",
            client_truth={"command_center_enabled": True, "economics_avg_margin_pct": 25.0},
            sb=object(),
        )
    assert view["economics"] == {"avg_margin_pct": 25.0, "break_even_roas": 4.0, "configured": True}
    assert view["action_queue"][0]["impact_brl"] == 375.0


def test_economics_endpoints_block_portal_viewer():
    v1_router = importlib.import_module("app.agency_api.v1.router")
    portal_auth = SimpleNamespace(scope="client_viewer", client_ids=["lk-sneakers"])
    with pytest.raises(HTTPException) as exc1:
        v1_router.get_client_economics_endpoint("lk-sneakers", _auth=portal_auth)
    assert exc1.value.status_code == 403

    with pytest.raises(HTTPException) as exc2:
        v1_router.put_client_economics_endpoint("lk-sneakers", {"avg_margin_pct": 25}, _auth=portal_auth)
    assert exc2.value.status_code == 403

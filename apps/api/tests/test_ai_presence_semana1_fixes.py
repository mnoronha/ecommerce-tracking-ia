"""Isolated unit tests for AI Presence Semana 1 Block 1 fixes:
1. scripts/presence_phase0/audit.py decrypting enc:v1: google_ads_refresh_token for GA4
2. core_web_vitals.py treating HTTP 429 as UNKNOWN (never 'ok') and resolving public site domains
3. AI Presence scheduled jobs recording execution lifecycle in core_job_runs
"""
from __future__ import annotations

import importlib.util
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.core import job_run_tracker, scheduler_setup
from app.services import core_web_vitals


def _load_phase0_audit():
    audit_path = Path(__file__).resolve().parents[3] / "scripts" / "presence_phase0" / "audit.py"
    spec = importlib.util.spec_from_file_location("presence_phase0_audit_test", audit_path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


# ── 1. audit.py token decryption for GA4 ──────────────────────────────────────


def test_audit_ga4_decrypts_encrypted_refresh_token(monkeypatch):
    audit_mod = _load_phase0_audit()
    captured: dict = {}

    monkeypatch.setattr(
        audit_mod.crypto,
        "decrypt_secret",
        lambda raw: "plain-refresh-token" if raw == "enc:v1:ciphertext" else raw,
    )

    def fake_fetch_ai_traffic(prop, token, start_dt, end_dt):
        captured["prop"] = prop
        captured["token"] = token
        captured["days"] = (end_dt - start_dt).days
        return {"summary": {"sessions": 14}}

    monkeypatch.setattr(audit_mod.ga4_reporting, "fetch_ai_traffic", fake_fetch_ai_traffic)

    status, evidence = audit_mod.ga4(
        {"ga4_property_id": "348553567", "google_ads_refresh_token": "enc:v1:ciphertext"},
        date(2026, 12, 10),
    )
    assert status == "PASS"
    assert "14" in evidence
    assert captured["prop"] == "348553567"
    assert captured["token"] == "plain-refresh-token"


def test_audit_domain_prefers_public_domain_over_myshopify():
    audit_mod = _load_phase0_audit()
    client = {
        "search_console_site_url": "sc-domain:lksneakers.com.br",
        "shopify_store_domain": "lksneakers.com.br",
        "shopify_domain": "lk-sneakerss.myshopify.com",
    }
    assert audit_mod.domain_for(client, None) == "lksneakers.com.br"
    assert audit_mod.domain_for({"shopify_store_domain": "www.dipua.com.br"}, None) == "www.dipua.com.br"


# ── 2. core_web_vitals.py 429 -> UNKNOWN + public domain resolution ───────────


class _FakeTable:
    def __init__(self, rows=None, store=None, name=""):
        self._rows = rows or []
        self._store = store if store is not None else []
        self._name = name

    def select(self, *args, **kwargs):
        return self

    def eq(self, *args, **kwargs):
        return self

    def limit(self, *args, **kwargs):
        return self

    def upsert(self, payload, **kwargs):
        self._store.append(("upsert", self._name, payload))
        return self

    def insert(self, payload, **kwargs):
        self._store.append(("insert", self._name, payload))
        return self

    def update(self, payload, **kwargs):
        self._store.append(("update", self._name, payload))
        return self

    def execute(self):
        return SimpleNamespace(data=self._rows)


class _FakeSupabase:
    def __init__(self, client_rows=None):
        self.ops: list = []
        self._client_rows = client_rows or []

    def table(self, name: str):
        if name == "clients":
            return _FakeTable(rows=self._client_rows, store=self.ops, name=name)
        return _FakeTable(rows=[], store=self.ops, name=name)


def test_cwv_resolve_client_url_prefers_public_domain_over_myshopify():
    lk = {
        "search_console_site_url": "sc-domain:lksneakers.com.br",
        "shopify_store_domain": None,
        "shopify_domain": "lk-sneakerss.myshopify.com",
    }
    assert core_web_vitals._resolve_client_url(lk) == "https://lksneakers.com.br"

    dipua = {
        "search_console_site_url": "https://www.dipua.com.br/",
        "shopify_store_domain": None,
        "shopify_domain": None,
    }
    assert core_web_vitals._resolve_client_url(dipua) == "https://www.dipua.com.br"

    clinic = {
        "search_console_site_url": None,
        "shopify_store_domain": None,
        "shopify_domain": None,
    }
    assert core_web_vitals._resolve_client_url(clinic, site_url="drtarciocaetano.com.br") == "https://drtarciocaetano.com.br"

    shopify_only = {
        "search_console_site_url": None,
        "shopify_store_domain": None,
        "shopify_domain": "lk-sneakerss.myshopify.com",
    }
    assert core_web_vitals._resolve_client_url(shopify_only) == "https://lk-sneakerss.myshopify.com"


def test_cwv_pagespeed_429_is_unknown_never_ok_and_no_false_optimization(monkeypatch):
    fake_sb = _FakeSupabase(
        client_rows=[{
            "id": "3e20e8b9-c1b5-449f-bc5c-eb0a00704387",
            "search_console_site_url": "sc-domain:lksneakers.com.br",
            "shopify_store_domain": None,
            "shopify_domain": "lk-sneakerss.myshopify.com",
        }]
    )
    monkeypatch.setattr(core_web_vitals, "get_supabase", lambda: fake_sb)
    monkeypatch.setattr(
        core_web_vitals.httpx,
        "get",
        lambda url, params=None, timeout=None: SimpleNamespace(status_code=429, json=lambda: {}),
    )

    result = core_web_vitals.check_client("3e20e8b9-c1b5-449f-bc5c-eb0a00704387")
    assert result["url"] == "https://lksneakers.com.br"
    assert result["status"] == "unknown"
    assert result["check_status"] == "UNKNOWN"
    assert result["mobile"]["http_status"] == 429
    assert result["desktop"]["http_status"] == 429

    upserts = [op for op in fake_sb.ops if op[0] == "upsert" and op[1] == "technical_seo_checks"]
    assert len(upserts) == 1
    assert upserts[0][2]["status"] in ("warning", "error")
    assert upserts[0][2]["status"] != "ok"
    assert upserts[0][2]["data"]["check_status"] == "UNKNOWN"

    opt_inserts = [op for op in fake_sb.ops if op[0] == "insert" and op[1] == "technical_optimizations"]
    assert opt_inserts == []


def test_cwv_poor_numeric_score_marks_error_and_creates_optimization(monkeypatch):
    fake_sb = _FakeSupabase(
        client_rows=[{
            "id": "84585b15-acdf-4d07-91b8-e5ae51d22ff5",
            "search_console_site_url": "https://www.dipua.com.br/",
            "shopify_store_domain": None,
            "shopify_domain": None,
        }]
    )
    monkeypatch.setattr(core_web_vitals, "get_supabase", lambda: fake_sb)
    monkeypatch.setattr(
        core_web_vitals,
        "check_page",
        lambda url, strategy: {
            "url": url,
            "strategy": strategy,
            "performance": 0.35 if strategy == "mobile" else 0.85,
            "opportunities": [],
        },
    )

    result = core_web_vitals.check_client("84585b15-acdf-4d07-91b8-e5ae51d22ff5")
    assert result["status"] == "error"
    assert result["check_status"] == "FAIL"
    opt_inserts = [op for op in fake_sb.ops if op[0] == "insert" and op[1] == "technical_optimizations"]
    assert len(opt_inserts) == 1


# ── 3. core_job_runs tracking for AI Presence scheduled jobs ──────────────────


def test_run_tracked_job_records_succeeded_with_rows_and_duration(monkeypatch):
    fake_sb = _FakeSupabase()
    monkeypatch.setattr(job_run_tracker, "get_supabase", lambda: fake_sb)

    summary = job_run_tracker.run_tracked_job(
        "merchant_center_daily_sync",
        lambda: {"clients": 1, "rows": 19120, "errors": []},
        run_key="merchant_center_daily_sync:20261210T050000",
    )

    assert summary["status"] == "SUCCEEDED"
    assert summary["rows"] == 19120
    assert summary["clients"] == 1
    assert summary["errors"] == 0
    assert summary["duration_ms"] >= 0

    inserts = [op for op in fake_sb.ops if op[0] == "insert" and op[1] == "core_job_runs"]
    updates = [op for op in fake_sb.ops if op[0] == "update" and op[1] == "core_job_runs"]
    assert len(inserts) == 1
    assert inserts[0][2]["status"] == "RUNNING"
    assert inserts[0][2]["job_type"] == "merchant_center_daily_sync"
    assert len(updates) == 1
    assert updates[0][2]["status"] == "SUCCEEDED"
    assert updates[0][2]["finished_at"] is not None


def test_run_tracked_job_records_failed_on_exception_without_raising(monkeypatch):
    fake_sb = _FakeSupabase()
    monkeypatch.setattr(job_run_tracker, "get_supabase", lambda: fake_sb)

    def boom():
        raise RuntimeError("upstream timeout")

    summary = job_run_tracker.run_tracked_job("search_console_daily_sync", boom)
    assert summary["status"] == "FAILED"
    assert summary["errors"] == 1
    assert "RuntimeError: upstream timeout" in (summary["error"] or "")

    updates = [op for op in fake_sb.ops if op[0] == "update" and op[1] == "core_job_runs"]
    assert len(updates) == 1
    assert updates[0][2]["status"] == "FAILED"


def test_scheduler_registers_all_five_ai_presence_jobs_with_tracked_wrappers():
    sched, _ = scheduler_setup.build_scheduler()
    jobs_by_id = {j.id: j.func for j in sched.get_jobs()}

    assert jobs_by_id["merchant_center_daily_sync"] is scheduler_setup._run_merchant_center_daily_sync
    assert jobs_by_id["search_console_daily_sync"] is scheduler_setup._run_search_console_daily_sync
    assert jobs_by_id["ai_visibility_weekly_collect"] is scheduler_setup._run_ai_visibility_weekly_collect
    assert jobs_by_id["ai_visibility_budget_reset"] is scheduler_setup._run_ai_visibility_budget_reset
    assert jobs_by_id["ai_visibility_monthly_reminder"] is scheduler_setup._run_ai_visibility_monthly_reminder

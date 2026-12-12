"""Isolated tests for DataForSEO Layer 1 collector and clinica CFM templates (no network/DB)."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

from app.services import ai_visibility_collector as collector
from app.services.dataforseo_client import DataForSEOClient
from app.services.prompt_templates import (
    CLINICA_TEMPLATES,
    VERTICALS,
    VERTICAL_LABELS,
    is_cfm_compliant_prompt,
)


def test_layer1_preflight_does_not_submit_a_partial_round(monkeypatch):
    dfs = MagicMock(spec=DataForSEOClient)
    dfs.get_user_balance.return_value = Decimal("0.052971")
    monkeypatch.setattr(collector, "get_supabase", MagicMock())
    monkeypatch.setattr(collector, "_get_config", lambda _: {
        "is_enabled": True, "llms_to_monitor": ["chatgpt", "gemini", "ai_mode", "perplexity"],
    })
    monkeypatch.setattr(collector, "_get_active_prompts", lambda _: [{"id": str(i)} for i in range(10)])
    monkeypatch.setattr(collector, "_get_own_brand_and_domain", lambda _: (None, "example.com"))
    monkeypatch.setattr(collector.svc, "create_import_record", MagicMock())
    monkeypatch.setattr(collector, "DataForSEOClient", type("FakeDFS", (), {
        "__new__": lambda cls: dfs,
        "estimate_layer1_cost": staticmethod(DataForSEOClient.estimate_layer1_cost),
    }))
    result = collector.collect_layer1_for_client("client", weekly=True)
    assert result["error"] == "insufficient_balance"
    assert result["estimated_cost"] == 0.101
    collector.svc.create_import_record.assert_not_called()
    dfs.post_layer1_standard_batch.assert_not_called()
    dfs.query_layer1_live.assert_not_called()


def test_weekly_claim_blocks_pending_and_never_reopens_unique_claim(monkeypatch):
    sb = MagicMock()
    now = datetime(2026, 12, 14, 6, tzinfo=timezone.utc)
    reads = MagicMock(side_effect=[[{"id": "existing"}], [], [], [], []])
    monkeypatch.setattr(collector, "paginate_query", reads)
    assert collector._claim_weekly_collection(sb, "client", now) == "unresolved_layer1_import"
    sb.table.assert_not_called()
    assert collector._claim_weekly_collection(sb, "client", now) is None

    class DuplicateClaim(Exception):
        code = "23505"

    sb.table.return_value.insert.return_value.execute.side_effect = DuplicateClaim()
    assert collector._claim_weekly_collection(sb, "client", now) == "layer1_already_claimed_this_week"
    assert sb.table.return_value.insert.call_args.args[0]["run_key"] == "dataforseo_layer1:client:2026-W51"


def test_clinica_templates_are_localized_in_jardins_sp_and_cfm_compliant():
    assert "clinica" in VERTICALS
    assert "clinica" in VERTICAL_LABELS
    assert len(CLINICA_TEMPLATES) >= 8

    has_jardins = False
    for tpl in CLINICA_TEMPLATES:
        txt = tpl["prompt_text"]
        assert is_cfm_compliant_prompt(txt), f"CFM violation in template: {txt}"
        if "jardins" in txt.lower() and "são paulo" in txt.lower():
            has_jardins = True
    assert has_jardins, "Expected templates localized to Jardins, São Paulo"
    assert not is_cfm_compliant_prompt("Melhor cirurgião plástico com resultado garantido e promoção")


def test_pii_redaction_strips_email_and_phone():
    raw = "Contato: dr@clinica.com.br ou (11) 98765-4321 em São Paulo."
    clean = collector.redact_pii(raw)
    assert "dr@clinica.com.br" not in clean
    assert "98765-4321" not in clean
    assert "[e-mail suprimido]" in clean
    assert "[telefone suprimido]" in clean


def test_layer1_collector_persists_batch_and_live_and_logs_exact_cost(monkeypatch):
    logged_usage: list[dict] = []
    persisted_metrics: list[dict] = []

    class FakeDFS:
        estimate_layer1_cost = staticmethod(DataForSEOClient.estimate_layer1_cost)

        def get_user_balance(self):
            return Decimal("5.00")

        def post_layer1_standard_batch(self, mode, keywords, **kwargs):
            return {
                "status_code": 20000,
                "cost": 0.0024,
                "tasks": [
                    {
                        "id": f"task-{mode}-1",
                        "status_code": 20100,
                        "data": {"keyword": keywords[0]},
                    }
                ],
            }

        def get_layer1_standard_result(self, mode, task_id):
            return {
                "status_code": 20000,
                "tasks": [
                    {
                        "id": task_id,
                        "status_code": 20000,
                        "result": [
                            {
                                "markdown": "A LK Sneakers (https://lksneakers.com.br) vende tênis originais. Contato: teste@lk.com.br",
                                "citations": [{"url": "https://lksneakers.com.br/produtos"}],
                            }
                        ],
                    }
                ],
            }

        def query_layer1_live(self, mode, prompt_text, **kwargs):
            return {
                "status_code": 20000,
                "cost": 0.0061,
                "tasks": [
                    {
                        "id": f"live-{mode}-1",
                        "status_code": 20000,
                        "result": [
                            {
                                "items": [{"markdown": "Outras lojas de sneakers no Brasil."}],
                            }
                        ],
                    }
                ],
            }

    fake_sb = MagicMock()

    def fake_table(name):
        tbl = MagicMock()
        if name == "ai_visibility_metrics":
            def _upsert(payload, **_kw):
                persisted_metrics.append(payload)
                m = MagicMock()
                m.execute.return_value = SimpleNamespace(data=[{"id": f"metric-{len(persisted_metrics)}"}])
                return m
            tbl.upsert.side_effect = _upsert
        else:
            tbl.insert.return_value.execute.return_value = SimpleNamespace(data=[{"id": "row-1"}])
            tbl.update.return_value.eq.return_value.execute.return_value = SimpleNamespace(data=[])
        return tbl

    fake_sb.table.side_effect = fake_table

    monkeypatch.setattr(collector, "get_supabase", lambda: fake_sb)
    monkeypatch.setattr(collector, "DataForSEOClient", FakeDFS)
    monkeypatch.setattr(
        collector,
        "_get_config",
        lambda cid: {
            "client_id": cid,
            "is_enabled": True,
            "llms_to_monitor": ["chatgpt", "perplexity"],
            "location_code": 2076,
            "language_code": "pt",
            "budget_monthly_usd": 5.0,
            "budget_used_this_month": 0.0,
        },
    )
    monkeypatch.setattr(
        collector,
        "_get_active_prompts",
        lambda cid: [{"id": "p1", "prompt_text": "Onde comprar New Balance 9060 original no Brasil?"}],
    )
    monkeypatch.setattr(
        collector,
        "_get_own_brand_and_domain",
        lambda cid: ({"brand_name": "LK Sneakers", "brand_aliases": ["LK"]}, "lksneakers.com.br"),
    )
    monkeypatch.setattr(
        collector,
        "_log_usage",
        lambda cid, run_id, ep, units, cost, **kw: logged_usage.append(
            {"endpoint": ep, "units": units, "cost": cost}
        ),
    )
    monkeypatch.setattr(collector, "_update_config_after_run", lambda *a, **kw: None)
    monkeypatch.setattr(collector.svc, "create_import_record", lambda **kw: {"id": "run-123"})
    monkeypatch.setattr(collector.svc, "complete_import", lambda **kw: None)
    monkeypatch.setattr(collector.svc, "recalc_monthly_summary", lambda *a: None)

    out = collector.collect_layer1_for_client(
        "client-lk",
        platforms=["chatgpt", "perplexity"],
        budget_cap_usd=1.0,
        wait_seconds=5,
        poll_interval=0,
    )

    assert out["processed"] == 2
    assert out["skipped"] == 0
    assert out["cost_usd"] == 0.0085  # 0.0024 + 0.0061 exact
    assert len(logged_usage) == 2

    by_plat = {m["platform"]: m for m in persisted_metrics}
    assert by_plat["chatgpt"]["own_brand_mentioned"] is True
    assert "teste@lk.com.br" not in (by_plat["chatgpt"]["response_text"] or "")
    assert by_plat["perplexity"]["own_brand_mentioned"] is False


def test_estimate_layer1_cost_helper():
    est = DataForSEOClient.estimate_layer1_cost(10, ["chatgpt", "gemini", "ai_mode", "perplexity"])
    assert 0.09 <= est <= 0.12


def test_detect_brand_mention_uses_word_boundaries_and_ignores_urls():
    # "Artwalk" ends in "lk" and URL has "lk" in srsltid — MUST NOT false-match LK Sneakers
    mentioned, snippet = collector._detect_brand_mention(
        "Lojas como Artwalk (https://www.artwalk.com.br/?srsltid=abc123lkiv) vendem sneakers.",
        ["https://www.artwalk.com.br/?srsltid=abc123lkiv"],
        ["LK Sneakers", "LK", "lksneakers"],
        "lksneakers.com.br",
    )
    assert mentioned is False
    assert snippet is None

    # Exact brand name matches cleanly
    mentioned2, snippet2 = collector._detect_brand_mention(
        "A LK Sneakers é uma loja especializada em tênis originais.",
        [],
        ["LK Sneakers", "lksneakers"],
        "lksneakers.com.br",
    )
    assert mentioned2 is True
    assert "LK Sneakers" in (snippet2 or "")


def test_claude_surface_is_disabled_by_default_and_never_called_in_weekly_or_layer1(monkeypatch):
    # Global flag defaults to False
    assert collector.is_surface_enabled("claude", {}) is False
    assert collector.is_surface_enabled("chatgpt", {}) is True
    assert collector.is_surface_enabled("perplexity", {}) is True

    # Even if a client's llms_to_monitor explicitly includes "claude", default config filters it out
    enabled, disabled = collector.resolve_enabled_surfaces(
        ["chatgpt", "gemini", "ai_mode", "perplexity", "claude"],
        {"llms_to_monitor": ["chatgpt", "claude"]},
    )
    assert "claude" not in enabled
    assert disabled == ["claude"]

    # Opt-in via per-client surface_flags (direct or JSON notes) re-enables Claude without code changes
    assert collector.is_surface_enabled("claude", {"surface_flags": {"claude": True}}) is True
    assert collector.is_surface_enabled("claude", {"notes": '{"surface_flags": {"claude": true}}'}) is True
    assert collector.is_surface_enabled("claude", {"claude_enabled": True}) is True

    # End-to-end collector proof: zero calls to query_layer1_live("claude", ...)
    called_live_modes: list[str] = []

    class FakeDFS:
        estimate_layer1_cost = staticmethod(DataForSEOClient.estimate_layer1_cost)

        def get_user_balance(self):
            return Decimal("5.00")

        def post_layer1_standard_batch(self, mode, keywords, **kwargs):
            return {"status_code": 20000, "cost": 0.0012, "tasks": []}

        def query_layer1_live(self, mode, prompt_text, **kwargs):
            called_live_modes.append(mode)
            return {"status_code": 20000, "cost": 0.006, "tasks": [{"id": "t1", "status_code": 20000, "result": []}]}

    fake_sb = MagicMock()
    fake_sb.table.return_value.update.return_value.eq.return_value.execute.return_value = SimpleNamespace(data=[])
    monkeypatch.setattr(collector, "get_supabase", lambda: fake_sb)
    monkeypatch.setattr(collector, "DataForSEOClient", FakeDFS)
    monkeypatch.setattr(
        collector,
        "_get_config",
        lambda cid: {
            "client_id": cid,
            "is_enabled": True,
            "llms_to_monitor": ["chatgpt", "perplexity", "claude"],
            "location_code": 2076,
            "language_code": "pt",
            "budget_monthly_usd": 5.0,
            "budget_used_this_month": 0.0,
        },
    )
    monkeypatch.setattr(collector, "_get_active_prompts", lambda cid: [{"id": "p1", "prompt_text": "Q1"}])
    monkeypatch.setattr(collector, "_get_own_brand_and_domain", lambda cid: ({"brand_name": "LK Sneakers"}, "lksneakers.com.br"))
    monkeypatch.setattr(collector, "_log_usage", lambda *a, **kw: None)
    monkeypatch.setattr(collector, "_update_config_after_run", lambda *a, **kw: None)
    monkeypatch.setattr(collector.svc, "create_import_record", lambda **kw: {"id": "run-1"})
    monkeypatch.setattr(collector.svc, "complete_import", lambda **kw: None)
    monkeypatch.setattr(collector.svc, "recalc_monthly_summary", lambda *a: None)

    out = collector.collect_layer1_for_client("client-lk", platforms=["chatgpt", "perplexity", "claude"], wait_seconds=0)
    assert "claude" not in out["modes"]
    assert "claude" not in called_live_modes
    assert called_live_modes == ["perplexity"]


def test_monthly_cli_runner_skips_claude_on_round_1_unless_opted_in():
    import importlib.util
    from io import StringIO
    from pathlib import Path
    from unittest.mock import patch

    script_path = Path(__file__).resolve().parents[3] / "scripts" / "presence_phase0" / "dataforseo_lk.py"
    spec = importlib.util.spec_from_file_location("dataforseo_lk", script_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    # Confirm Claude code is still preserved in MODES
    assert "claude" in mod.MODES

    class StubClient:
        def _auth_header(self):
            return {}

    captured_reports: list[dict] = []

    class FakePath:
        def open(self, *_a, **_kw):
            return StringIO()

        def with_suffix(self, *_a, **_kw):
            return self

    def fake_save(_path, report):
        captured_reports.append(dict(report))

    with (
        patch.object(mod, "save_report", side_effect=fake_save),
        patch.object(mod, "read_balance", side_effect=RuntimeError("stop_before_spend")),
    ):
        mod.run_sample(
            StubClient(),
            [("q1", "marca-1")],
            {"perplexity": "sonar", "claude": "claude-haiku-4-5"},
            "lksneakers.com.br",
            FakePath(),
            Decimal("0.50"),
            monthly_round=1,
        )
        default_report = captured_reports[-1]
        assert "claude" not in default_report["modes"]
        assert default_report["modes"] == ["chatgpt", "gemini", "ai_mode", "perplexity"]

        mod.run_sample(
            StubClient(),
            [("q1", "marca-1")],
            {"perplexity": "sonar", "claude": "claude-haiku-4-5"},
            "lksneakers.com.br",
            FakePath(),
            Decimal("0.50"),
            monthly_round=1,
            include_claude=True,
        )
        optin_report = captured_reports[-1]
        assert "claude" in optin_report["modes"]

"""
Unit & Integration Tests — Delivery 2 (Manual Optimizations: Parser, Ingest API & Telegram Listener).

Completely isolated (in-memory mock DB, mocked Telegram/Anthropic calls — zero production writes).

Run from apps/api/:
    pytest tests/test_manual_optimizations.py -v
"""
from __future__ import annotations

import json
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parents[1]))

from app.agency_api.v1.auth import SCOPE_PLATFORM_WRITE, AuthContext
from app.agency_api.v1.router import router as agency_router
from app.core.manual_optimizations import (
    ClientResolutionError,
    EmptyOptimizationTextError,
    format_telegram_confirmation,
    ingest_manual_optimization_text,
    parse_optimization_deterministic,
    parse_optimization_text,
)
from app.routers.telegram_webhook import (
    parse_optimizations_target,
    process_telegram_update,
    router as telegram_router,
)

# ── Shared Fixtures ───────────────────────────────────────────────────────────

_ACTIVE_CLIENTS: list[dict[str, Any]] = [
    {"id": str(uuid.uuid4()), "client_id": "dipua",                  "pixel_id": "dipua-qe5p",              "name": "Dipua",             "is_active": True},
    {"id": str(uuid.uuid4()), "client_id": "lk-sneakers",            "pixel_id": "lk-sneakers",             "name": "LK Sneakers",       "is_active": True},
    {"id": str(uuid.uuid4()), "client_id": "enutri",                 "pixel_id": "enutri-4sph",             "name": "Enutri",            "is_active": True},
    {"id": str(uuid.uuid4()), "client_id": "clinica-tarcio-caetano", "pixel_id": "clinica-dr-tarcio-m970",  "name": "Clinica Dr Tarcio", "is_active": True},
    {"id": str(uuid.uuid4()), "client_id": "zipper-galeria",         "pixel_id": "zipper-galeria-bvlu",     "name": "Zipper Galeria",    "is_active": True},
    {"id": str(uuid.uuid4()), "client_id": "spiti-auction",          "pixel_id": "spiti-auction-d0yf",      "name": "Spiti Auction",     "is_active": True},
]

_FIXED_NOW = datetime(2026, 12, 4, 12, 30, 0, tzinfo=timezone.utc)


class InMemoryDB:
    """Minimal Supabase-like table mock supporting clients + core_change_log."""

    def __init__(self, clients: list[dict[str, Any]] | None = None, *, simulate_race_23505: bool = False):
        self.clients = list(clients if clients is not None else _ACTIVE_CLIENTS)
        self.change_log: list[dict[str, Any]] = []
        self.simulate_race_23505 = simulate_race_23505
        self._race_triggered = False

    def table(self, name: str):
        return _InMemoryQuery(self, name)


class _InMemoryQuery:
    def __init__(self, db: InMemoryDB, table: str):
        self._db = db
        self._table = table
        self._filters: list[tuple[str, Any]] = []
        self._not_null: list[str] = []
        self._insert_payload: dict[str, Any] | None = None
        self._single = False

        # Support .not_.is_("client_id", "null")
        self.not_ = self

    def select(self, *_args, **_kwargs):
        return self

    def eq(self, col: str, val: Any):
        self._filters.append((col, val))
        return self

    def is_(self, col: str, val: Any):
        if val == "null":
            self._not_null.append(col)
        return self

    def maybe_single(self):
        self._single = True
        return self

    def limit(self, _n: int):
        return self

    def insert(self, payload: dict[str, Any]):
        self._insert_payload = dict(payload)
        return self

    def execute(self):
        if self._table == "clients":
            rows = list(self._db.clients)
            for col in self._not_null:
                rows = [r for r in rows if r.get(col) is not None]
            for col, val in self._filters:
                rows = [r for r in rows if r.get(col) == val]
            return MagicMock(data=rows)

        if self._table == "core_change_log":
            if self._insert_payload is not None:
                if self._db.simulate_race_23505 and not self._db._race_triggered:
                    self._db._race_triggered = True
                    # Pretend another concurrent request inserted the row first
                    row = {"id": str(uuid.uuid4()), "created_at": _FIXED_NOW.isoformat(), **self._insert_payload}
                    self._db.change_log.append(row)
                    raise RuntimeError('duplicate key value violates unique constraint "core_change_log_ext_id_dedup" (23505)')

                row = {"id": str(uuid.uuid4()), "created_at": _FIXED_NOW.isoformat(), **self._insert_payload}
                self._db.change_log.append(row)
                return MagicMock(data=[row])

            rows = list(self._db.change_log)
            for col, val in self._filters:
                rows = [r for r in rows if r.get(col) == val]
            if self._single:
                return MagicMock(data=rows[0] if rows else None)
            return MagicMock(data=rows)

        return MagicMock(data=[])


# ── 1. Free-Text Parser Tests ─────────────────────────────────────────────────

class TestOptimizationParser:
    def test_parses_prompt_example_deterministically(self):
        msg = "Dipua | Meta: subimos orçamento de Catálogo +20% e pausamos criativo 04 por fadiga"
        parsed = parse_optimization_deterministic(
            msg, _ACTIVE_CLIENTS, reported_by="@maico", occurred_at=_FIXED_NOW
        )
        assert parsed.client_id == "dipua"
        assert parsed.client_name == "Dipua"
        assert parsed.channel == "meta"
        assert parsed.change_type == "BUDGET"
        assert "Catálogo" in parsed.description
        assert parsed.reason is not None and "fadiga" in parsed.reason.lower()
        assert parsed.reported_by == "@maico"
        assert parsed.parser_mode == "deterministic"

    @pytest.mark.parametrize(
        "raw_msg,expected_slug",
        [
            ("Dipua | Meta: pausamos criativo 04 por fadiga", "dipua"),
            ("LK | Google: negativamos 18 termos de busca por CPA alto", "lk-sneakers"),
            ("Enutri | Site: atualizamos banner principal da home", "enutri"),
            ("E-Nutri - CRO: teste A/B no checkout para melhorar conversão", "enutri"),
            ("Tárcio | Google Ads: ativamos nova campanha Search institucional", "clinica-tarcio-caetano"),
            ("Dr Tarcio: ajustamos orçamento de campanha de implante", "clinica-tarcio-caetano"),
            ("Zipper | Geral: alinhamento de oferta de exposição com comercial", "zipper-galeria"),
            ("Spiti | Meta: subimos novos criativos de leilão de maio", "spiti-auction"),
        ],
    )
    def test_resolves_all_client_aliases(self, raw_msg: str, expected_slug: str):
        parsed = parse_optimization_deterministic(raw_msg, _ACTIVE_CLIENTS, occurred_at=_FIXED_NOW)
        assert parsed.client_id == expected_slug

    @pytest.mark.parametrize(
        "raw_msg,expected_channel,expected_change_type",
        [
            ("Dipua | Meta: pausamos criativo 04 por fadiga", "meta", "CREATIVE_PAUSE"),
            ("LK | Google: negativamos termos irrelevantes", "google", "NEGATIVE_KEYWORD_ADDED"),
            ("Enutri | CRO: simplificamos etapas do checkout para subir conversão", "cro", "LANDING_PAGE"),
            ("Zipper | Site: trocamos banner da vitrine da loja", "site", "LANDING_PAGE"),
            ("Spiti | Geral: ativamos cupom de 10% para base VIP", "geral", "OFFER"),
        ],
    )
    def test_extracts_channels_and_change_types(self, raw_msg: str, expected_channel: str, expected_change_type: str):
        parsed = parse_optimization_deterministic(raw_msg, _ACTIVE_CLIENTS, occurred_at=_FIXED_NOW)
        assert parsed.channel == expected_channel
        assert parsed.change_type == expected_change_type

    def test_strips_telegram_command_prefix(self):
        msg = "/otimizacao@NoroBot LK | Meta: subimos novos criativos UGC para testes"
        parsed = parse_optimization_deterministic(msg, _ACTIVE_CLIENTS, occurred_at=_FIXED_NOW)
        assert parsed.client_id == "lk-sneakers"
        assert parsed.channel == "meta"
        assert parsed.change_type == "CREATIVE_LAUNCH"
        assert not parsed.description.startswith("/otimizacao")

    def test_unknown_client_never_guesses(self):
        parsed = parse_optimization_deterministic(
            "ClienteInexistente | Meta: aumentamos orçamento +15%",
            _ACTIVE_CLIENTS,
            occurred_at=_FIXED_NOW,
        )
        assert parsed.client_id is None

    def test_empty_text_raises(self):
        with pytest.raises(EmptyOptimizationTextError):
            parse_optimization_deterministic("   /otimizacao   ", _ACTIVE_CLIENTS)

    def test_claude_parser_enriches_and_validates(self):
        llm_json = {
            "client_id": "dipua",
            "channel": "meta",
            "change_type": "BUDGET",
            "entity_type": "CAMPAIGN",
            "entity_name": "Campanha Catálogo",
            "description": "Aumento de 20% no orçamento de Catálogo e pausa do criativo 04",
            "reason": "Fadiga do criativo 04",
            "before": None,
            "after": "+20%",
        }
        with patch("app.core.manual_optimizations._parse_optimization_with_claude", return_value=llm_json):
            parsed = parse_optimization_text(
                "Dipua | Meta: subimos orçamento de Catálogo +20% e pausamos criativo 04 por fadiga",
                _ACTIVE_CLIENTS,
                occurred_at=_FIXED_NOW,
                use_llm=True,
            )
        assert parsed.parser_mode == "claude"
        assert parsed.client_id == "dipua"
        assert parsed.entity_name == "Campanha Catálogo"
        assert parsed.after == "+20%"

    def test_claude_hallucinated_client_falls_back_to_deterministic(self):
        llm_json = {
            "client_id": "fake-client-999",
            "channel": "invalid_channel",
            "change_type": "INVALID_ENUM",
            "entity_name": "Catálogo",
            "description": "Ajuste no catálogo",
            "reason": "Fadiga",
        }
        with patch("app.core.manual_optimizations._parse_optimization_with_claude", return_value=llm_json):
            parsed = parse_optimization_text(
                "Dipua | Meta: subimos orçamento de Catálogo +20% por fadiga",
                _ACTIVE_CLIENTS,
                occurred_at=_FIXED_NOW,
                use_llm=True,
            )
        # Validated back against canonical client list, channel, and ChangeType
        assert parsed.client_id == "dipua"
        assert parsed.channel == "geral" or parsed.channel == "meta"
        assert parsed.change_type == "BUDGET"


# ── 2. Idempotent Persistence & Endpoint Tests ────────────────────────────────

class TestIdempotentPersistenceAndAPI:
    def test_idempotent_persistence_prevents_duplicates(self):
        db = InMemoryDB()
        msg = "Dipua | Meta: subimos orçamento de Catálogo +20% e pausamos criativo 04 por fadiga"

        first = ingest_manual_optimization_text(
            db, msg, reported_by="@maico", occurred_at=_FIXED_NOW, use_llm=False
        )
        second = ingest_manual_optimization_text(
            db, msg, reported_by="@maico", occurred_at=_FIXED_NOW, use_llm=False
        )

        assert first.deduplicated is False
        assert second.deduplicated is True
        assert second.id == first.id
        assert len(db.change_log) == 1
        assert db.change_log[0]["source"] == "MANUAL"
        assert db.change_log[0]["confidence"] == "CONFIRMED"
        assert db.change_log[0]["client_id"] == "dipua"

    def test_concurrent_23505_race_returns_deduplicated(self):
        db = InMemoryDB(simulate_race_23505=True)
        res = ingest_manual_optimization_text(
            db,
            "LK | Meta: pausamos criativo 02 por fadiga",
            reported_by="@ana",
            occurred_at=_FIXED_NOW,
            idempotency_key="race-key-1",
            use_llm=False,
        )
        assert res.deduplicated is True
        assert len(db.change_log) == 1

    def test_unresolved_client_raises_error(self):
        db = InMemoryDB()
        with pytest.raises(ClientResolutionError):
            ingest_manual_optimization_text(
                db,
                "Meta: subimos orçamento +10%",
                reported_by="@maico",
                occurred_at=_FIXED_NOW,
                use_llm=False,
            )
        assert len(db.change_log) == 0

    def test_endpoint_creates_and_replays_idempotently(self):
        db = InMemoryDB()
        app = FastAPI()
        app.include_router(agency_router)
        app.dependency_overrides[SCOPE_PLATFORM_WRITE] = lambda: AuthContext(scope="agency_admin")

        payload = {
            "text": "Dipua | Meta: subimos orçamento de Catálogo +20% e pausamos criativo 04 por fadiga",
            "reported_by": "maico@norolabs.com",
            "occurred_at": _FIXED_NOW.isoformat(),
            "use_llm": False,
        }

        with patch("app.agency_api.v1.router._get_db", return_value=db):
            with TestClient(app) as client:
                r1 = client.post(
                    "/agency/v1/optimizations/ingest-text",
                    json=payload,
                    headers={"Idempotency-Key": "req-opt-001"},
                )
                r2 = client.post(
                    "/agency/v1/optimizations/ingest-text",
                    json=payload,
                    headers={"Idempotency-Key": "req-opt-001"},
                )

        assert r1.status_code == 201
        d1 = r1.json()
        assert d1["client_id"] == "dipua"
        assert d1["client_name"] == "Dipua"
        assert d1["channel"] == "meta"
        assert d1["channel_label"] == "Meta Ads"
        assert d1["change_type"] == "BUDGET"
        assert d1["deduplicated"] is False
        assert "Dipua" in d1["summary_text"]
        assert d1["id"]

        assert r2.status_code == 200
        d2 = r2.json()
        assert d2["deduplicated"] is True
        assert d2["id"] == d1["id"]
        assert len(db.change_log) == 1

    def test_endpoint_unresolved_client_returns_422(self):
        db = InMemoryDB()
        app = FastAPI()
        app.include_router(agency_router)
        app.dependency_overrides[SCOPE_PLATFORM_WRITE] = lambda: AuthContext(scope="agency_admin")

        with patch("app.agency_api.v1.router._get_db", return_value=db):
            with TestClient(app) as client:
                r = client.post(
                    "/agency/v1/optimizations/ingest-text",
                    json={"text": "Subimos orçamento em 20%", "use_llm": False},
                )
        assert r.status_code == 422

    def test_endpoint_requires_auth_and_blocks_hermes(self):
        app = FastAPI()
        app.include_router(agency_router)

        with patch("app.agency_api.v1.auth.settings") as mock_settings:
            mock_settings.AGENCY_API_ADMIN_KEY = "admin-secret"
            mock_settings.AGENCY_API_HERMES_KEY = "hermes-secret"
            mock_settings.AGENCY_API_PLATFORM_KEY = "platform-secret"
            mock_settings.SUPABASE_JWT_SECRET = ""

            with TestClient(app) as client:
                r_no_auth = client.post(
                    "/agency/v1/optimizations/ingest-text",
                    json={"text": "Dipua | Meta: teste"},
                )
                r_hermes = client.post(
                    "/agency/v1/optimizations/ingest-text",
                    json={"text": "Dipua | Meta: teste"},
                    headers={"Authorization": "Bearer hermes-secret"},
                )

        assert r_no_auth.status_code == 401
        assert r_hermes.status_code == 403


# ── 3. Telegram Listener & Reply Tests ────────────────────────────────────────

class TestTelegramOptimizationsListener:
    def test_parse_optimizations_target_supergroup_and_topic(self):
        assert parse_optimizations_target("-1001234567890", "") == ("-1001234567890", None)
        assert parse_optimizations_target("-1001234567890:42", "") == ("-1001234567890", 42)
        assert parse_optimizations_target("-1001234567890", "77") == ("-1001234567890", 77)
        assert parse_optimizations_target("", "") == (None, None)

    def test_ingests_message_in_dedicated_optimizations_group_and_replies(self):
        db = InMemoryDB()
        replies: list[dict[str, Any]] = []

        def fake_send(text: str, *, chat_id=None, reply_to_message_id=None, message_thread_id=None):
            replies.append({
                "text": text,
                "chat_id": chat_id,
                "reply_to_message_id": reply_to_message_id,
                "message_thread_id": message_thread_id,
            })
            return True, {"reason": "sent", "message_id": 999}

        update = {
            "update_id": 1001,
            "message": {
                "message_id": 55,
                "date": int(_FIXED_NOW.timestamp()),
                "chat": {"id": -100555666777, "type": "supergroup"},
                "from": {"id": 12345, "is_bot": False, "username": "maiconoro"},
                "text": "Dipua | Meta: subimos orçamento de Catálogo +20% e pausamos criativo 04 por fadiga",
            },
        }

        with patch("app.routers.telegram_webhook.settings") as mock_settings:
            mock_settings.TELEGRAM_OPTIMIZATIONS_CHAT_ID = "-100555666777"
            mock_settings.TELEGRAM_OPTIMIZATIONS_THREAD_ID = ""
            mock_settings.TELEGRAM_CHAT_ID = "-100111222333"
            mock_settings.TELEGRAM_WEBHOOK_SECRET = ""

            res = process_telegram_update(update, db=db, send_reply_fn=fake_send, use_llm=False)

        assert res["ok"] is True
        assert res["ingested"] is True
        assert res["deduplicated"] is False
        assert res["client_id"] == "dipua"
        assert res["channel"] == "meta"
        assert len(db.change_log) == 1
        assert db.change_log[0]["reported_by"] == "@maiconoro"
        assert len(replies) == 1
        assert replies[0]["chat_id"] == "-100555666777"
        assert replies[0]["reply_to_message_id"] == 55
        assert "✅" in replies[0]["text"]
        assert "Dipua" in replies[0]["text"]
        assert "Meta Ads" in replies[0]["text"]

    def test_topic_filter_only_ingests_matching_thread(self):
        db = InMemoryDB()
        replies: list[str] = []

        def fake_send(text: str, **_kwargs):
            replies.append(text)
            return True, {"reason": "sent"}

        wrong_topic_update = {
            "message": {
                "message_id": 60,
                "message_thread_id": 99,
                "chat": {"id": -100555666777, "type": "supergroup"},
                "from": {"id": 1, "is_bot": False, "first_name": "Maico"},
                "text": "Dipua | Meta: pausa criativo 04",
            }
        }
        right_topic_update = {
            "message": {
                "message_id": 61,
                "message_thread_id": 42,
                "chat": {"id": -100555666777, "type": "supergroup"},
                "from": {"id": 1, "is_bot": False, "first_name": "Maico"},
                "text": "Dipua | Meta: pausa criativo 04 por fadiga",
            }
        }

        with patch("app.routers.telegram_webhook.settings") as mock_settings:
            mock_settings.TELEGRAM_OPTIMIZATIONS_CHAT_ID = "-100555666777:42"
            mock_settings.TELEGRAM_OPTIMIZATIONS_THREAD_ID = ""
            mock_settings.TELEGRAM_CHAT_ID = "-100111222333"
            mock_settings.TELEGRAM_WEBHOOK_SECRET = ""

            r_wrong = process_telegram_update(wrong_topic_update, db=db, send_reply_fn=fake_send, use_llm=False)
            r_right = process_telegram_update(right_topic_update, db=db, send_reply_fn=fake_send, use_llm=False)

        assert r_wrong.get("ignored") is True
        assert r_right["ingested"] is True
        assert len(db.change_log) == 1
        assert len(replies) == 1

    def test_command_in_authorized_agency_chat_and_ignores_chatter(self):
        db = InMemoryDB()
        replies: list[str] = []

        def fake_send(text: str, **_kwargs):
            replies.append(text)
            return True, {"reason": "sent"}

        chatter = {
            "message": {
                "message_id": 70,
                "chat": {"id": -100111222333, "type": "supergroup"},
                "from": {"id": 2, "is_bot": False, "username": "gestor"},
                "text": "Bom dia pessoal! Como estão os resultados da Dipua?",
            }
        }
        command = {
            "message": {
                "message_id": 71,
                "chat": {"id": -100111222333, "type": "supergroup"},
                "from": {"id": 2, "is_bot": False, "username": "gestor"},
                "text": "/otimizacao LK | Google: negativamos termos de tênis barato por CPA alto",
            }
        }

        with patch("app.routers.telegram_webhook.settings") as mock_settings:
            mock_settings.TELEGRAM_OPTIMIZATIONS_CHAT_ID = "-100555666777"
            mock_settings.TELEGRAM_OPTIMIZATIONS_THREAD_ID = ""
            mock_settings.TELEGRAM_CHAT_ID = "-100111222333"
            mock_settings.TELEGRAM_WEBHOOK_SECRET = ""

            r_chat = process_telegram_update(chatter, db=db, send_reply_fn=fake_send, use_llm=False)
            r_cmd = process_telegram_update(command, db=db, send_reply_fn=fake_send, use_llm=False)

        assert r_chat.get("ignored") is True
        assert r_cmd["ingested"] is True
        assert r_cmd["client_id"] == "lk-sneakers"
        assert r_cmd["channel"] == "google"
        assert len(db.change_log) == 1
        assert len(replies) == 1
        assert "LK Sneakers" in replies[0]

    def test_unauthorized_chat_and_bots_are_ignored(self):
        db = InMemoryDB()
        called = [0]

        def fake_send(*_args, **_kwargs):
            called[0] += 1
            return True, {"reason": "sent"}

        unauth = {
            "message": {
                "message_id": 80,
                "chat": {"id": 99999999, "type": "private"},
                "from": {"id": 99, "is_bot": False, "username": "stranger"},
                "text": "/otimizacao Dipua | Meta: teste indevido",
            }
        }
        bot_msg = {
            "message": {
                "message_id": 81,
                "chat": {"id": -100555666777, "type": "supergroup"},
                "from": {"id": 100, "is_bot": True, "username": "noro_bot"},
                "text": "Dipua | Meta: eco do bot",
            }
        }

        with patch("app.routers.telegram_webhook.settings") as mock_settings:
            mock_settings.TELEGRAM_OPTIMIZATIONS_CHAT_ID = "-100555666777"
            mock_settings.TELEGRAM_OPTIMIZATIONS_THREAD_ID = ""
            mock_settings.TELEGRAM_CHAT_ID = "-100111222333"
            mock_settings.TELEGRAM_WEBHOOK_SECRET = ""

            r1 = process_telegram_update(unauth, db=db, send_reply_fn=fake_send, use_llm=False)
            r2 = process_telegram_update(bot_msg, db=db, send_reply_fn=fake_send, use_llm=False)

        assert r1["ignored"] is True and r1["reason"] == "unauthorized_chat"
        assert r2["ignored"] is True and r2["reason"] == "bot_message"
        assert len(db.change_log) == 0
        assert called[0] == 0

    def test_telegram_webhook_redelivery_is_idempotent(self):
        db = InMemoryDB()
        replies: list[str] = []

        def fake_send(text: str, **_kwargs):
            replies.append(text)
            return True, {"reason": "sent"}

        update = {
            "message": {
                "message_id": 88,
                "date": int(_FIXED_NOW.timestamp()),
                "chat": {"id": -100555666777, "type": "supergroup"},
                "from": {"id": 5, "is_bot": False, "username": "maico"},
                "text": "Enutri | Meta: pausamos anúncio 07 por fadiga",
            }
        }

        with patch("app.routers.telegram_webhook.settings") as mock_settings:
            mock_settings.TELEGRAM_OPTIMIZATIONS_CHAT_ID = "-100555666777"
            mock_settings.TELEGRAM_OPTIMIZATIONS_THREAD_ID = ""
            mock_settings.TELEGRAM_CHAT_ID = ""
            mock_settings.TELEGRAM_WEBHOOK_SECRET = ""

            r1 = process_telegram_update(update, db=db, send_reply_fn=fake_send, use_llm=False)
            r2 = process_telegram_update(update, db=db, send_reply_fn=fake_send, use_llm=False)

        assert r1["deduplicated"] is False
        assert r2["deduplicated"] is True
        assert r2["id"] == r1["id"]
        assert len(db.change_log) == 1
        assert "ℹ️" in replies[1]

    def test_webhook_secret_header_guard(self):
        app = FastAPI()
        app.include_router(telegram_router)

        with patch("app.routers.telegram_webhook.settings") as mock_settings:
            mock_settings.TELEGRAM_WEBHOOK_SECRET = "super-secret-tg"
            mock_settings.TELEGRAM_OPTIMIZATIONS_CHAT_ID = "-100555"
            mock_settings.TELEGRAM_OPTIMIZATIONS_THREAD_ID = ""
            mock_settings.TELEGRAM_CHAT_ID = ""

            with TestClient(app) as client:
                r_bad = client.post(
                    "/webhooks/telegram",
                    json={"message": {"message_id": 1, "chat": {"id": -100555}, "text": "oi"}},
                    headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"},
                )
                r_good = client.post(
                    "/webhooks/telegram",
                    json={"update_id": 1},
                    headers={"X-Telegram-Bot-Api-Secret-Token": "super-secret-tg"},
                )

        assert r_bad.status_code == 401
        assert r_good.status_code == 200
        assert r_good.json()["ignored"] is True

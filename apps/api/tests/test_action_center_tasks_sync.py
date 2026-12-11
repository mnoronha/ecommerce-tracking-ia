"""Isolated unit tests for Action Center core_tasks & Notion re-sync (PR 2b)."""

import importlib
from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from app.agency_api.v1.schemas import NotionSyncState, TaskStatus, TaskUpdate


class _FakeTasksTable:
    def __init__(self, store: dict):
        self.store = store
        self._op = None
        self._filters = {}
        self._in_filters = {}
        self._payload = None

    def select(self, *_args, **_kwargs):
        self._op = "select"
        return self

    def insert(self, payload):
        self._op = "insert"
        self._payload = dict(payload)
        return self

    def update(self, payload):
        self._op = "update"
        self._payload = dict(payload)
        return self

    def eq(self, col, val):
        self._filters[col] = val
        return self

    def in_(self, col, vals):
        self._in_filters[col] = set(vals)
        return self

    def order(self, *_args, **_kwargs):
        return self

    def limit(self, *_args, **_kwargs):
        return self

    def execute(self):
        rows = self.store.setdefault("core_tasks", [])
        if self._op == "select":
            matched = []
            for r in rows:
                if any(r.get(k) != v for k, v in self._filters.items()):
                    continue
                if any(r.get(k) not in vs for k, vs in self._in_filters.items()):
                    continue
                matched.append(dict(r))
            return SimpleNamespace(data=matched)
        if self._op == "insert":
            rec = dict(self._payload)
            rec.setdefault("id", f"00000000-0000-0000-0000-00000000000{len(rows) + 1}")
            rows.append(rec)
            return SimpleNamespace(data=[dict(rec)])
        if self._op == "update":
            tid = self._filters.get("id")
            for r in rows:
                if r.get("id") == tid:
                    r.update(self._payload)
                    self.store.setdefault("updates", []).append(dict(self._payload))
                    return SimpleNamespace(data=[dict(r)])
            return SimpleNamespace(data=[])
        return SimpleNamespace(data=[])


class _FakeDB:
    def __init__(self, store: dict):
        self.store = store

    def table(self, name: str):
        assert name == "core_tasks"
        return _FakeTasksTable(self.store)


def test_update_task_marks_sync_state_pending_for_notion_propagation():
    v1_router = importlib.import_module("app.agency_api.v1.router")
    now = datetime.now(timezone.utc).isoformat()
    store = {
        "core_tasks": [
            {
                "id": "00000000-0000-0000-0000-000000000099",
                "client_id": "lk-sneakers",
                "title": "Revisar feed online",
                "description": "Corrigir GTINs",
                "status": "OPEN",
                "priority": "HIGH",
                "owner": None,
                "due_date": None,
                "source_type": "alert",
                "source_id": "00000000-0000-0000-0000-000000000010",
                "visibility_scope": "AGENCY_ONLY",
                "external_task_id": "notion-page-1",
                "external_system": "notion",
                "sync_state": "synced",
                "created_at": now,
                "updated_at": now,
            }
        ]
    }
    db = _FakeDB(store)
    with patch.object(v1_router, "_get_db", return_value=db):
        # 1. Operator edits owner, due_date, status -> sync_state MUST reset to 'pending'
        out = v1_router.update_task(
            "00000000-0000-0000-0000-000000000099",
            TaskUpdate(owner="Maicon", due_date=date(2026, 12, 18), status=TaskStatus.IN_PROGRESS),
        )
        assert out.owner == "Maicon"
        assert str(out.due_date) == "2026-12-18"
        assert out.status == TaskStatus.IN_PROGRESS
        assert out.sync_state == NotionSyncState.PENDING

        # 2. Explicit Notion sync writeback (`sync_state=SYNCED`) must NOT be overwritten to pending
        out_synced = v1_router.update_task(
            "00000000-0000-0000-0000-000000000099",
            TaskUpdate(sync_state=NotionSyncState.SYNCED),
        )
        assert out_synced.sync_state == NotionSyncState.SYNCED


def test_create_task_from_source_deduplicates_alerts_and_recommendations():
    v1_router = importlib.import_module("app.agency_api.v1.router")
    store = {"core_tasks": []}
    db = _FakeDB(store)
    fake_meta = {"id": "3e20e8b9-c1b5-449f-bc5c-eb0a00704387", "client_id": "lk-sneakers"}

    with patch.object(v1_router, "_get_db", return_value=db), \
         patch.object(v1_router, "_load_client_meta", return_value=fake_meta):
        first = v1_router.create_task_from_source(
            "lk-sneakers",
            {
                "source_type": "alert",
                "source_id": "11111111-1111-1111-1111-111111111111",
                "title": "Investigar queda de captura GA4",
                "description": "TR-01 disparado",
                "owner": "Maicon",
                "due_date": "2026-12-15",
                "priority": "HIGH",
            },
        )
        assert first["created"] is True
        assert first["task"]["sync_state"] == "pending"
        assert first["task"]["owner"] == "Maicon"
        assert len(store["core_tasks"]) == 1

        # Second call with same (source_type, source_id) MUST NOT duplicate
        second = v1_router.create_task_from_source(
            "lk-sneakers",
            {
                "source_type": "alert",
                "source_id": "11111111-1111-1111-1111-111111111111",
                "title": "Investigar queda de captura GA4",
            },
        )
        assert second["created"] is False
        assert second["task"]["id"] == first["task"]["id"]
        assert len(store["core_tasks"]) == 1

        # Invalid source_type -> 422
        with pytest.raises(HTTPException) as exc_info:
            v1_router.create_task_from_source(
                "lk-sneakers",
                {"source_type": "unknown", "source_id": "abc"},
            )
        assert exc_info.value.status_code == 422

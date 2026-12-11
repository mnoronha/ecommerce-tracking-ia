"""Isolated test ensuring scheduled weekly AI Presence audits skip disabled clients (e.g. Dipua)."""

from types import SimpleNamespace
from unittest.mock import patch

from app.services.noro_presence import engine


class _FakeQuery:
    def __init__(self, rows):
        self._rows = rows

    def select(self, *_args, **_kwargs):
        return self

    def eq(self, col, val):
        self._rows = [r for r in self._rows if r.get(col) == val]
        return self

    def execute(self):
        return SimpleNamespace(data=list(self._rows))


class _FakeSB:
    def __init__(self, tables):
        self._tables = tables

    def table(self, name):
        return _FakeQuery(self._tables.get(name, []))


def test_run_weekly_presence_audits_only_runs_enabled_clients():
    fake_sb = _FakeSB({
        "dataforseo_configs": [
            {"client_id": "lk-uuid", "is_enabled": True},
            {"client_id": "clinica-uuid", "is_enabled": True},
            {"client_id": "dipua-uuid", "is_enabled": False},
        ],
        "clients": [
            {"id": "lk-uuid", "client_id": "lk-sneakers", "pixel_id": "lk-sneakers", "is_active": True},
            {"id": "clinica-uuid", "client_id": "clinica-tarcio-caetano", "pixel_id": "clinica-tarcio-caetano", "is_active": True},
            {"id": "dipua-uuid", "client_id": "dipua", "pixel_id": "dipua", "is_active": True},
            {"id": "zipper-uuid", "client_id": "zipper-galeria", "pixel_id": "zipper-galeria", "is_active": True},
        ],
    })
    ran_ids: list[str] = []

    def fake_run_audit(cid: str, run_cwv_live: bool = True):
        ran_ids.append(cid)
        return {"checks": [{"id": "c1"}]}

    with patch.object(engine, "get_supabase", return_value=fake_sb), \
         patch.object(engine, "run_presence_audit", side_effect=fake_run_audit), \
         patch.object(engine.time, "sleep", return_value=None):
        res = engine.run_weekly_presence_audits()

    assert ran_ids == ["lk-uuid", "clinica-uuid"]
    assert "dipua-uuid" not in ran_ids
    assert "zipper-uuid" not in ran_ids
    assert res == {"clients": 2, "rows": 2, "errors": []}

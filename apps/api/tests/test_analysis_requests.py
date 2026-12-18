from __future__ import annotations

import importlib
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.agency_api.v1 import auth as agency_auth
from app.core.analysis_requests import enqueue_analysis_request

agency_router_mod = importlib.import_module("app.agency_api.v1.router")


class _MemQueueSB:
    def __init__(self, *, enabled: bool = True, max_per_hour: int = 2):
        self.enabled = enabled
        self.max_per_hour = max_per_hour
        self.rows: list[dict] = []

    def table(self, name: str):
        return _MemTbl(self, name)


class _MemTbl:
    def __init__(self, sb: _MemQueueSB, name: str):
        self.sb = sb
        self.name = name
        self._filters: dict = {}
        self._in: dict = {}
        self._gte: dict = {}
        self._insert: dict | None = None
        self._update: dict | None = None

    def select(self, *_a, **_k): return self
    def eq(self, k, v): self._filters[k] = v; return self
    def in_(self, k, vals): self._in[k] = set(vals); return self
    def gte(self, k, v): self._gte[k] = v; return self
    def order(self, *_a, **_k): return self
    def limit(self, *_a, **_k): return self
    def insert(self, row): self._insert = dict(row); return self
    def update(self, patch): self._update = dict(patch); return self

    def execute(self):
        if self.name == "clients":
            return SimpleNamespace(data=[{"id": "uuid-enutri", "client_id": "enutri", "name": "Enutri"}])
        if self.name == "core_client_truth":
            return SimpleNamespace(data=[{
                "client_truth": {
                    "realtime_analysis_requests_enabled": self.sb.enabled,
                    "analysis_requests_max_per_hour": self.sb.max_per_hour,
                }
            }])
        if self.name == "analysis_requests":
            if self._insert is not None:
                row = {
                    "id": str(uuid4()),
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    **self._insert,
                }
                self.sb.rows.append(row)
                return SimpleNamespace(data=[row])
            matched = [
                r for r in self.sb.rows
                if all(r.get(k) == v for k, v in self._filters.items())
                and all(r.get(k) in vals for k, vals in self._in.items())
                and all(str(r.get(k) or "") >= str(v) for k, v in self._gte.items())
            ]
            if self._update is not None:
                for r in matched:
                    r.update(self._update)
                return SimpleNamespace(data=matched)
            return SimpleNamespace(data=matched)
        return SimpleNamespace(data=[])


def test_enqueue_flag_dedup_and_hourly_limit():
    sb_off = _MemQueueSB(enabled=False)
    r_off = enqueue_analysis_request("uuid-enutri", "enutri", "critical_alert", "alert-1", sb=sb_off)
    assert r_off["enqueued"] is False and r_off["reason"] == "flag_disabled"

    sb = _MemQueueSB(enabled=True, max_per_hour=2)
    r1 = enqueue_analysis_request("uuid-enutri", "enutri", "critical_alert", "alert-1", sb=sb)
    assert r1["enqueued"] is True

    # Dedup open request
    r_dup = enqueue_analysis_request("uuid-enutri", "enutri", "critical_alert", "alert-1", sb=sb)
    assert r_dup["enqueued"] is False and r_dup["reason"] == "duplicate_open"

    # Second distinct request allowed; third hits hourly rate limit (max=2)
    r2 = enqueue_analysis_request("uuid-enutri", "enutri", "data_health_degraded", "dh-1", sb=sb)
    assert r2["enqueued"] is True
    r3 = enqueue_analysis_request("uuid-enutri", "enutri", "op09_efficiency_drop", "op09-1", sb=sb)
    assert r3["enqueued"] is False and r3["reason"] == "hourly_rate_limited"


def test_hermes_endpoints_list_claim_done_and_reject_anon_and_platform(monkeypatch):
    monkeypatch.setattr(agency_auth.settings, "AGENCY_API_HERMES_KEY", "hermes-secret")
    monkeypatch.setattr(agency_auth.settings, "AGENCY_API_PLATFORM_KEY", "platform-secret")
    sb = _MemQueueSB(enabled=True, max_per_hour=5)
    req = enqueue_analysis_request("uuid-enutri", "enutri", "high_opportunity", "op-1", priority=1, sb=sb)["request"]
    monkeypatch.setattr(agency_router_mod, "_get_db", lambda: sb)

    app = FastAPI()
    app.include_router(agency_router_mod.router)
    client = TestClient(app)

    # Anon -> 401; platform_web -> 403
    assert client.get("/agency/v1/analysis-requests").status_code == 401
    assert client.get("/agency/v1/analysis-requests", headers={"Authorization": "Bearer platform-secret"}).status_code == 403

    # Hermes lists pending
    h_hdr = {"Authorization": "Bearer hermes-secret"}
    lst = client.get("/agency/v1/analysis-requests?client_id=enutri&status=pending", headers=h_hdr)
    assert lst.status_code == 200
    assert lst.json()["count"] == 1

    # Hermes claims -> done
    rid = req["id"]
    c_res = client.patch(f"/agency/v1/analysis-requests/{rid}", json={"status": "claimed"}, headers=h_hdr)
    assert c_res.status_code == 200 and c_res.json()["status"] == "claimed"

    d_res = client.patch(f"/agency/v1/analysis-requests/{rid}", json={"status": "done"}, headers=h_hdr)
    assert d_res.status_code == 200 and d_res.json()["status"] == "done"

    # Re-claiming a done request -> 409 Conflict
    bad = client.patch(f"/agency/v1/analysis-requests/{rid}", json={"status": "claimed"}, headers=h_hdr)
    assert bad.status_code == 409

    # Publishable key -> 401
    pub = client.get("/agency/v1/analysis-requests", headers={"Authorization": "Bearer sb_publishable_fake"})
    assert pub.status_code == 401

    # hermes_service CANNOT approve recommendations (SCOPE_RECOMMENDATION_APPROVE is agency_admin only -> 403)
    rec_id = str(uuid4())
    r_approve = client.post(
        f"/agency/v1/recommendations/{rec_id}/approve",
        json={"actor": "hermes"},
        headers=h_hdr,
    )
    assert r_approve.status_code == 403


def test_require_client_access_blocks_cross_tenant_client_credential():
    from fastapi import HTTPException
    import pytest

    client_ctx = agency_auth.AuthContext(scope="client_viewer", client_ids=["uuid-enutri"])
    # Own client -> allowed
    agency_router_mod.require_client_access(client_ctx, "uuid-enutri")
    # Different client -> 403 Forbidden
    with pytest.raises(HTTPException) as exc_info:
        agency_router_mod.require_client_access(client_ctx, "uuid-lk-sneakers")
    assert exc_info.value.status_code == 403


def test_claim_returns_409_on_double_claim_and_result_is_idempotent(monkeypatch):
    monkeypatch.setattr(agency_auth.settings, "AGENCY_API_HERMES_KEY", "hermes-secret")
    sb = _MemQueueSB(enabled=True, max_per_hour=5)
    enq = enqueue_analysis_request("uuid-enutri", "enutri", "high_opportunity", "opp-claim-409", sb=sb)
    req_id = enq["request"]["id"]
    monkeypatch.setattr(agency_router_mod, "_get_db", lambda: sb)

    app = FastAPI()
    app.include_router(agency_router_mod.router)
    client = TestClient(app)
    h_hdr = {"Authorization": "Bearer hermes-secret"}

    # Anon/publishable rejected with 401
    assert client.post(f"/agency/v1/analysis-requests/{req_id}/claim").status_code == 401
    assert client.post(
        f"/agency/v1/analysis-requests/{req_id}/result",
        json={"summary": "ok"},
        headers={"Authorization": "Bearer sb_publishable_fake"},
    ).status_code == 401

    # First claim succeeds (200)
    r1 = client.post(f"/agency/v1/analysis-requests/{req_id}/claim", headers=h_hdr)
    assert r1.status_code == 200, r1.text
    assert r1.json()["status"] == "claimed"

    # Second claim returns 409 Conflict (both POST /claim and PATCH)
    r2 = client.post(f"/agency/v1/analysis-requests/{req_id}/claim", headers=h_hdr)
    assert r2.status_code == 409, r2.text
    r2_patch = client.patch(
        f"/agency/v1/analysis-requests/{req_id}",
        json={"status": "claimed"},
        headers=h_hdr,
    )
    assert r2_patch.status_code == 409, r2_patch.text

    # POST /result stores payload and finalizes (idempotent_replay=False)
    res_body = {"status": "done", "result": {"summary": "Diagnóstico concluído", "actions": ["Revisar CPC"]}}
    r3 = client.post(
        f"/agency/v1/analysis-requests/{req_id}/result",
        json=res_body,
        headers={**h_hdr, "Idempotency-Key": "idem-key-001"},
    )
    assert r3.status_code == 200, r3.text
    assert r3.json()["status"] == "done"
    assert r3.json()["idempotent_replay"] is False
    assert r3.json()["result_payload"]["summary"] == "Diagnóstico concluído"

    # Replay with SAME Idempotency-Key -> 200 idempotent_replay=True
    r4 = client.post(
        f"/agency/v1/analysis-requests/{req_id}/result",
        json=res_body,
        headers={**h_hdr, "Idempotency-Key": "idem-key-001"},
    )
    assert r4.status_code == 200, r4.text
    assert r4.json()["idempotent_replay"] is True

    # Replay with DIFFERENT Idempotency-Key -> 409 Conflict
    r5 = client.post(
        f"/agency/v1/analysis-requests/{req_id}/result",
        json={"status": "done", "result": {"summary": "Outro resultado"}},
        headers={**h_hdr, "Idempotency-Key": "idem-key-different"},
    )
    assert r5.status_code == 409, r5.text

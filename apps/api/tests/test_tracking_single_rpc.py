"""Unit tests for single-RPC tracking ingest, parity with legacy path, fallback, and 60s token cache."""

from __future__ import annotations

from types import SimpleNamespace

from app.core.tracking_ingestion import (
    ingest_events,
    invalidate_single_rpc_flag_cache,
)


class _MemStore:
    def __init__(self, *, fail_rpc: bool = False):
        self.sessions: list[dict] = []
        self.identities: list[dict] = []
        self.events: list[dict] = []
        self.fail_rpc = fail_rpc
        self.rpc_calls = 0

    def rpc(self, fn_name: str, params: dict):
        assert fn_name == "ingest_tracking_event_v1"
        self.rpc_calls += 1

        class _Exec:
            def __init__(self, outer, p):
                self.outer = outer
                self.p = p

            def execute(self):
                if self.outer.fail_rpc:
                    raise RuntimeError("RPC simulated failure")
                cid = self.p["p_client_id"]
                ev = self.p["p_event"]
                eid = ev.get("event_id")
                if eid and any(r["client_id"] == cid and r["event_id"] == eid for r in self.outer.events):
                    return SimpleNamespace(data={"duplicate": True, "session_created": False, "identity_action": "none"})
                sid = ev.get("session_id")
                s_created = False
                if sid and not any(r["client_id"] == cid and r["session_id"] == sid for r in self.outer.sessions):
                    self.outer.sessions.append({
                        "client_id": cid,
                        "session_id": sid,
                        "visitor_cookie_id": ev.get("visitor_cookie_id") or "",
                        "utm_source": ev.get("utm_source"),
                        "utm_medium": ev.get("utm_medium"),
                        "utm_campaign": ev.get("utm_campaign"),
                        "landing_url": ev.get("url"),
                    })
                    s_created = True
                vid = ev.get("visitor_cookie_id")
                id_action = "none"
                ident = ev.get("identity") or {}
                c_adv = ident.get("consent_advertising")
                if vid:
                    existing = next((r for r in self.outer.identities if r["client_id"] == cid and r["visitor_cookie_id"] == vid), None)
                    if existing:
                        if c_adv is False:
                            for col in ("gclid", "gbraid", "wbraid", "fbc", "fbp", "last_ip_address", "last_user_agent"):
                                existing[col] = None
                        else:
                            for k in ("gclid", "gbraid", "wbraid", "fbc", "fbp", "last_ip_address", "last_user_agent"):
                                if ident.get(k) is not None:
                                    existing[k] = ident[k]
                        existing["consent_advertising"] = c_adv if c_adv is not None else existing.get("consent_advertising")
                        id_action = "updated"
                    else:
                        row = {"client_id": cid, "visitor_cookie_id": vid, "consent_advertising": c_adv}
                        for k in ("gclid", "gbraid", "wbraid", "fbc", "fbp", "last_ip_address", "last_user_agent"):
                            row[k] = None if c_adv is False else ident.get(k)
                        self.outer.identities.append(row)
                        id_action = "inserted"
                self.outer.events.append({
                    "client_id": cid,
                    "event_id": eid,
                    "event_type": ev.get("event_type"),
                    "session_id": sid,
                    "visitor_cookie_id": vid,
                    "url": ev.get("url"),
                    "consent_advertising": ev.get("consent_advertising"),
                })
                return SimpleNamespace(data={"duplicate": False, "session_created": s_created, "identity_action": id_action})

        return _Exec(self, params)


class _FakeTable:
    def __init__(self, store: _MemStore, table_name: str, rpc_flag: bool):
        self.store = store
        self.table_name = table_name
        self.rpc_flag = rpc_flag
        self._filters = {}
        self._insert_data = None
        self._update_data = None

    def select(self, *_a, **_k): return self
    def eq(self, k, v):
        self._filters[k] = v
        return self
    def in_(self, k, v):
        self._filters[k] = v
        return self
    def order(self, *_a, **_k): return self
    def limit(self, *_a, **_k): return self
    def maybe_single(self): return self

    def insert(self, payload):
        self._insert_data = payload
        return self

    def update(self, payload):
        self._update_data = payload
        return self

    def execute(self):
        if self.table_name == "clients":
            return SimpleNamespace(data=[{"client_id": "enutri"}])
        if self.table_name == "core_client_truth":
            return SimpleNamespace(data=[{"client_truth": {"tracking_single_rpc_enabled": self.rpc_flag}}])

        target = {
            "tracking_sessions": self.store.sessions,
            "tracking_identities": self.store.identities,
            "tracking_events": self.store.events,
        }.get(self.table_name)
        if target is None:
            return SimpleNamespace(data=[])

        if self._insert_data is not None:
            rows = self._insert_data if isinstance(self._insert_data, list) else [self._insert_data]
            for r in rows:
                target.append({k: r.get(k) for k in r})
            return SimpleNamespace(data=rows)

        if self._update_data is not None:
            for r in target:
                if all(r.get(k) == v for k, v in self._filters.items()):
                    r.update(self._update_data)
            return SimpleNamespace(data=[])

        matched = [
            r for r in target
            if all((r.get(k) in v if isinstance(v, list) else r.get(k) == v) for k, v in self._filters.items())
        ]
        return SimpleNamespace(data=matched[0] if (self.table_name in ("tracking_sessions", "tracking_identities") and matched and len(matched) == 1) else matched)


class _FakeSB:
    def __init__(self, store: _MemStore, *, rpc_flag: bool):
        self.store = store
        self.rpc_flag = rpc_flag

    def table(self, name: str):
        return _FakeTable(self.store, name, self.rpc_flag)

    def rpc(self, fn_name: str, params: dict):
        return self.store.rpc(fn_name, params)


def _mk_event(eid="ev-1", consent_adv=True, gclid="gclid-123"):
    return SimpleNamespace(
        event_id=eid,
        event_name="page_view",
        session_id="sess-1",
        visitor_cookie_id="vis-1",
        url="https://enutri.com.br/produto",
        referrer=None,
        utm_source="google",
        utm_medium="cpc",
        utm_campaign="camp1",
        utm_content=None,
        utm_term=None,
        fbp="fbp-1" if consent_adv else None,
        fbc=None,
        gclid=gclid if consent_adv else None,
        gbraid=None,
        wbraid=None,
        ga_client_id="ga-1",
        ga_session_id="gas-1",
        order_id=None,
        product_id=None,
        product_name=None,
        value=None,
        product_price=None,
        product_quantity=None,
        product_category=None,
        checkout_token=None,
        variant_id=None,
        sku=None,
        consent_analytics=True,
        consent_advertising=consent_adv,
        event_source="pixel",
        properties={"consent": {"analytics": True, "advertising": consent_adv}},
        occurred_at="2026-12-17T16:00:00Z",
    )


def test_single_rpc_matches_legacy_path_across_all_three_tables():
    invalidate_single_rpc_flag_cache()
    s_leg = _MemStore()
    s_rpc = _MemStore()
    sb_leg = _FakeSB(s_leg, rpc_flag=False)
    sb_rpc = _FakeSB(s_rpc, rpc_flag=True)
    meta = {"ip": "1.2.3.4", "user_agent": "Mozilla/5.0"}

    # 1. Insert with consent_advertising=True
    ev1 = _mk_event("ev-1", consent_adv=True)
    r_leg_1 = ingest_events(sb_leg, "cid-1", [ev1], meta)
    invalidate_single_rpc_flag_cache()
    r_rpc_1 = ingest_events(sb_rpc, "cid-1", [ev1], meta)
    assert r_leg_1 == r_rpc_1
    assert s_rpc.rpc_calls == 1

    # 2. Duplicate event_id
    r_leg_dup = ingest_events(sb_leg, "cid-1", [ev1], meta)
    invalidate_single_rpc_flag_cache()
    r_rpc_dup = ingest_events(sb_rpc, "cid-1", [ev1], meta)
    assert r_leg_dup == r_rpc_dup

    # 3. Consent revoked -> clears gclid/fbp/IP/UA identically
    ev2 = _mk_event("ev-2", consent_adv=False, gclid=None)
    r_leg_2 = ingest_events(sb_leg, "cid-1", [ev2], meta)
    invalidate_single_rpc_flag_cache()
    r_rpc_2 = ingest_events(sb_rpc, "cid-1", [ev2], meta)
    assert r_leg_2 == r_rpc_2

    assert len(s_leg.sessions) == len(s_rpc.sessions) == 1
    assert len(s_leg.events) == len(s_rpc.events) == 2
    assert s_leg.identities[0]["gclid"] is None and s_rpc.identities[0]["gclid"] is None
    assert s_leg.identities[0]["last_ip_address"] is None and s_rpc.identities[0]["last_ip_address"] is None


def test_single_rpc_automatic_fallback_on_error():
    invalidate_single_rpc_flag_cache()
    s_err = _MemStore(fail_rpc=True)
    sb_err = _FakeSB(s_err, rpc_flag=True)
    res = ingest_events(sb_err, "cid-1", [_mk_event("ev-fb")], {"ip": "1.2.3.4", "user_agent": "UA"})
    assert s_err.rpc_calls == 1
    assert res["events_inserted"] == 1
    assert len(s_err.events) == 1


def test_tracking_token_60s_cache_and_invalidation():
    from app.agency_api.v1.auth import (
        _get_cached_tracking_token,
        _set_cached_tracking_token,
        invalidate_tracking_token_cache,
    )

    invalidate_tracking_token_cache()
    _set_cached_tracking_token("hash-1", "cid-1", 100.0)
    assert _get_cached_tracking_token("hash-1", 130.0) == "cid-1"
    assert _get_cached_tracking_token("hash-1", 161.0) is None
    _set_cached_tracking_token("hash-2", "cid-2", 200.0)
    invalidate_tracking_token_cache(client_uuid="cid-2")
    assert _get_cached_tracking_token("hash-2", 210.0) is None

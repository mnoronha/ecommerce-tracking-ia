"""
Noro Tracking Ingestion — Phase 7.

Stores raw evidence only. Invariants:
- ZERO Meta CAPI sends
- ZERO Google Enhanced Conversion sends
- ZERO Platform writes (no Agency API mutations)
- No raw email, no raw phone, no probabilistic identity matching
- No cross-client data access
- Purchase events are NOT Business Truth (Shopify/Core Business remains canonical)
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Optional

from .ingest_timing import ingest_stage, tracking_db

logger = logging.getLogger(__name__)

_VALID_EVENT_NAMES = frozenset(
    {"page_view", "view_item", "add_to_cart", "begin_checkout", "purchase"}
)
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
_FILTER_SAFE_EVENT_ID = re.compile(r"[A-Za-z0-9_.:-]{1,64}")

# Maps Phase 7 API event names to the legacy tracking_events.event_type CHECK values.
_EVENT_TYPE_MAP = {
    "page_view": "pageview",
    "view_item": "view_product",
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _occurred_iso(event) -> str:
    occ = getattr(event, "occurred_at", None)
    if occ is None:
        return _now_iso()
    return occ.isoformat() if hasattr(occ, "isoformat") else str(occ)


# ── v4.3 helpers ──────────────────────────────────────────────────────────────
#
# Columns added by migration 067. Writes try them first and fall back to the
# Phase 7 column set if the migration has not been applied yet, so deploying
# the code before the migration never breaks ingestion.

_V43_EVENT_COLUMNS = (
    "checkout_token", "variant_id", "sku", "gclid", "ga_session_id",
    "consent_analytics", "consent_advertising", "event_source",
)
_V43_IDENTITY_COLUMNS = (
    "ga_session_id", "consent_advertising", "consent_updated_at",
    "last_ip_address", "last_user_agent",
)


def _props(event) -> dict:
    p = getattr(event, "properties", None)
    return p if isinstance(p, dict) else {}


def _bool_or_none(value) -> Optional[bool]:
    return value if isinstance(value, bool) else None


def extract_consent(event) -> tuple[Optional[bool], Optional[bool]]:
    """
    Return (analytics, advertising) consent as recorded by the browser.

    - Storefront tracker v4.3+: properties.consent = {analytics, advertising, source}
    - Shopify Custom Pixel v2+: properties.identity.consent = {analytics, marketing, storefront}
      where storefront is the cart attribute "a<0|1>m<0|1>".
    - Anything older: (None, None) = unknown.
    """
    props = _props(event)
    c = props.get("consent")
    if isinstance(c, dict):
        return _bool_or_none(c.get("analytics")), _bool_or_none(c.get("advertising"))

    ident = props.get("identity")
    if isinstance(ident, dict) and isinstance(ident.get("consent"), dict):
        pc = ident["consent"]
        analytics = _bool_or_none(pc.get("analytics"))
        marketing = _bool_or_none(pc.get("marketing"))
        storefront = pc.get("storefront")
        if isinstance(storefront, str) and re.fullmatch(r"a[01]m[01]", storefront):
            sf_marketing = storefront.endswith("m1")
            marketing = sf_marketing if marketing is None else (marketing and sf_marketing)
            if analytics is None:
                analytics = storefront[1] == "1"
        return analytics, marketing
    return None, None


def extract_event_source(event) -> str:
    props = _props(event)
    if props.get("source") == "shopify_web_pixel" or props.get("purchase_source") == "shopify_web_pixel":
        return "shopify_web_pixel"
    if props.get("tracker_version"):
        return "storefront"
    return "server"


def extract_checkout_token(event) -> Optional[str]:
    token = _props(event).get("checkout_token")
    return str(token) if token else None


def _missing_column_error(exc: Exception, columns: tuple) -> bool:
    msg = str(exc).lower()
    return getattr(exc, "code", None) == "PGRST204" or (
        "column" in msg and any(col in msg for col in columns)
    )


def _write_resilient(op, row: dict, optional_cols: tuple):
    """
    Run op(row). If it fails because a v4.3 column does not exist yet,
    retry once without the optional columns.
    """
    try:
        return op(row)
    except Exception as exc:
        stripped = {k: v for k, v in row.items() if k not in optional_cols}
        if stripped != row and _missing_column_error(exc, optional_cols):
            logger.warning("tracking_optional_columns_unavailable")
            return op(stripped)
        raise


# ── Validation ────────────────────────────────────────────────────────────────


def validate_event(event) -> tuple[bool, Optional[str]]:
    """Return (ok, rejection_reason). Validates schema-level rules not caught by Pydantic."""
    if not getattr(event, "event_id", None) or not str(event.event_id).strip():
        return False, "event_id is required"
    if getattr(event, "event_name", None) not in _VALID_EVENT_NAMES:
        return False, f"unknown event_name '{event.event_name}'"
    if event.event_name == "purchase":
        if not getattr(event, "order_id", None):
            return False, "purchase requires order_id"
        if getattr(event, "value", None) is None:
            return False, "purchase requires value"
        if not getattr(event, "currency", None):
            return False, "purchase requires currency"
    if getattr(event, "currency", None) and not _CURRENCY_RE.match(event.currency):
        return False, "currency must be 3 uppercase ISO 4217 letters (e.g. BRL, USD)"
    if getattr(event, "value", None) is not None and event.value < 0:
        return False, "value must be non-negative"
    if getattr(event, "product_quantity", None) is not None and event.product_quantity < 1:
        return False, "product_quantity must be a positive integer"
    return True, None


# ── Deduplication ─────────────────────────────────────────────────────────────


def _check_duplicate(sb, client_uuid: str, event_id: str) -> bool:
    """Return True if this client already has a tracking_event with this event_id."""
    try:
        query = (
            sb.table("tracking_events")
            .select("id")
            .eq("client_id", client_uuid)
            .eq("event_id", event_id)
            .limit(1)
        )
        return bool(tracking_db("db_dedup", query).data)
    except Exception:
        logger.warning("tracking_dedup_check_failed")
        return False


def _batch_duplicates(sb, client_uuid: str, events: list) -> tuple[set[str], set[str]]:
    ids = {event.event_id for event in events if _FILTER_SAFE_EVENT_ID.fullmatch(event.event_id)}
    if len(ids) < 2:
        return set(), set()
    try:
        result = tracking_db(
            "db_dedup_batch",
            sb.table("tracking_events")
            .select("event_id")
            .eq("client_id", client_uuid)
            .in_("event_id", sorted(ids))
            .limit(len(ids)),
        )
        rows = result.data or []
        found = {row["event_id"] for row in rows}
        if len(rows) >= len(ids) and len(found) < len(ids):
            logger.warning(
                "tracking_batch_dedup_limit_reached count=%d distinct=%d",
                len(rows),
                len(found),
            )
        return ids, found
    except Exception:
        logger.warning("tracking_batch_dedup_fallback")
        return set(), set()


# ── Session resolution ────────────────────────────────────────────────────────


def _resolve_session(sb, client_uuid: str, event) -> bool:
    """
    Ensure a session row exists for this (client_id, session_id).

    First-touch invariant: landing_url and utm_* are set only on creation.
    Subsequent events reuse the existing row without overwriting attribution.

    Returns True if a new session was created, False if reused.
    """
    if not getattr(event, "session_id", None):
        return False

    try:
        query = (
            sb.table("tracking_sessions")
            .select("id")
            .eq("client_id", client_uuid)
            .eq("session_id", event.session_id)
            .maybe_single()
        )
        check = tracking_db("db_session_lookup", query)
        if check is not None and check.data:
            return False

        tracking_db("db_session_insert", sb.table("tracking_sessions").insert({
            "client_id":          client_uuid,
            "session_id":         event.session_id,
            "visitor_cookie_id":  getattr(event, "visitor_cookie_id", None) or "",
            "started_at":         _occurred_iso(event),
            "event_count":        1,
            "utm_source":         getattr(event, "utm_source", None),
            "utm_medium":         getattr(event, "utm_medium", None),
            "utm_campaign":       getattr(event, "utm_campaign", None),
            "landing_url":        getattr(event, "url", None),
        }))
        return True

    except Exception:
        logger.warning("tracking_session_resolve_failed")
        return False


# ── Identity resolution ───────────────────────────────────────────────────────


def _identity_signals(event, request_meta: Optional[dict]) -> dict:
    """
    Non-null identity signals carried by this event.

    Click ids are only present when the browser had advertising consent
    (enforced by tracker v4.3+). IP / User-Agent are stored only when the
    event explicitly records advertising consent — they exist solely for
    future ad-platform matching (Meta CAPI).
    """
    signals: dict = {}
    for col in ("fbp", "fbc", "gclid", "gbraid", "wbraid", "ga_client_id", "ga_session_id"):
        val = getattr(event, col, None)
        if val:
            signals[col] = val

    _, advertising = extract_consent(event)
    if advertising is not None:
        signals["consent_advertising"] = advertising
        signals["consent_updated_at"] = _now_iso()
    if advertising is True and request_meta:
        if request_meta.get("ip"):
            signals["last_ip_address"] = request_meta["ip"]
        if request_meta.get("user_agent"):
            signals["last_user_agent"] = str(request_meta["user_agent"])[:512]
    return signals


def _resolve_identity(sb, client_uuid: str, event, request_meta: Optional[dict] = None) -> tuple[bool, bool]:
    """
    Upsert a tracking_identity keyed on (client_id, visitor_cookie_id).

    Deterministic only — no probabilistic matching.
    No raw email or phone stored.
    Identities NEVER cross client boundaries.

    Returns (identity_created: bool, identity_linked: bool).
    """
    vid = getattr(event, "visitor_cookie_id", None)
    if not vid:
        return False, False

    now = _now_iso()
    signals = _identity_signals(event, request_meta)
    try:
        query = (
            sb.table("tracking_identities")
            .select("id")
            .eq("client_id", client_uuid)
            .eq("visitor_cookie_id", vid)
            .maybe_single()
        )
        check = tracking_db("db_identity_lookup", query)
        if check is not None and check.data:
            update_data: dict = {"last_seen_at": now, **signals}
            # Consent revoked: drop stored ad identifiers for this visitor.
            if signals.get("consent_advertising") is False:
                for col in ("gclid", "gbraid", "wbraid", "fbc", "fbp", "last_ip_address", "last_user_agent"):
                    update_data[col] = None
            _write_resilient(
                lambda row: tracking_db("db_identity_update", sb.table("tracking_identities").update(row)
                .eq("client_id", client_uuid).eq("visitor_cookie_id", vid)),
                update_data,
                _V43_IDENTITY_COLUMNS,
            )
            return False, True

        _write_resilient(
            lambda row: tracking_db("db_identity_insert", sb.table("tracking_identities").insert(row)),
            {
                "client_id":         client_uuid,
                "visitor_cookie_id": vid,
                "first_seen_at":     now,
                "last_seen_at":      now,
                **signals,
            },
            _V43_IDENTITY_COLUMNS,
        )
        return True, False

    except Exception:
        logger.warning("tracking_identity_resolve_failed")
        return False, False


# ── Attribution inputs ────────────────────────────────────────────────────────


def _store_attribution_input(sb, client_uuid: str, event) -> None:
    """
    Store raw attribution evidence for purchase events.

    Uses ON CONFLICT DO NOTHING — first-touch wins.
    No-op for non-purchase events.
    """
    if getattr(event, "event_name", None) != "purchase":
        return
    order_id = getattr(event, "order_id", None)
    if not order_id:
        return
    try:
        tracking_db("db_attribution_upsert", sb.table("tracking_attribution_inputs").upsert(
            {
                "client_id":        client_uuid,
                "order_id":         order_id,
                "session_id":       getattr(event, "session_id", None),
                "visitor_cookie_id": getattr(event, "visitor_cookie_id", None),
                "utm_source":       getattr(event, "utm_source", None),
                "utm_medium":       getattr(event, "utm_medium", None),
                "utm_campaign":     getattr(event, "utm_campaign", None),
                "fbp":              getattr(event, "fbp", None),
                "fbc":              getattr(event, "fbc", None),
                "fbclid":           getattr(event, "fbclid", None),
                "gclid":            getattr(event, "gclid", None),
                "gbraid":           getattr(event, "gbraid", None),
                "wbraid":           getattr(event, "wbraid", None),
                "ga_client_id":     getattr(event, "ga_client_id", None),
            },
            on_conflict="client_id,order_id",
            ignore_duplicates=True,
        ))
    except Exception:
        logger.warning("tracking_attribution_input_failed")


# ── Main ingestion orchestrator ───────────────────────────────────────────────


_SINGLE_RPC_CACHE_TTL_S = 60.0
_SINGLE_RPC_LOCK = __import__("threading").Lock()
_SINGLE_RPC_FLAG_CACHE: dict[str, tuple[float, bool]] = {}


def invalidate_single_rpc_flag_cache(client_uuid: Optional[str] = None) -> None:
    with _SINGLE_RPC_LOCK:
        if client_uuid:
            _SINGLE_RPC_FLAG_CACHE.pop(client_uuid, None)
        else:
            _SINGLE_RPC_FLAG_CACHE.clear()


def _is_single_rpc_enabled(sb, client_uuid: str) -> bool:
    """Per-client feature flag (`core_client_truth.client_truth.tracking_single_rpc_enabled`), default False, cached 60s."""
    import time as _time
    now_m = _time.monotonic()
    with _SINGLE_RPC_LOCK:
        entry = _SINGLE_RPC_FLAG_CACHE.get(client_uuid)
        if entry and entry[0] > now_m:
            return entry[1]
    enabled = False
    try:
        crow = sb.table("clients").select("client_id").eq("id", client_uuid).limit(1).execute().data or []
        slug = crow[0].get("client_id") if crow else None
        if slug:
            trow = (
                sb.table("core_client_truth")
                .select("client_truth")
                .eq("client_id", slug)
                .order("created_at", desc=True)
                .limit(1)
                .execute()
            ).data or []
            if trow and isinstance(trow[0].get("client_truth"), dict):
                enabled = bool(trow[0]["client_truth"].get("tracking_single_rpc_enabled"))
    except Exception:
        enabled = False
    with _SINGLE_RPC_LOCK:
        _SINGLE_RPC_FLAG_CACHE[client_uuid] = (now_m + _SINGLE_RPC_CACHE_TTL_S, enabled)
    return enabled


def _build_rpc_event_payload(client_uuid: str, event, request_meta: Optional[dict]) -> dict:
    extra_props: dict = dict(getattr(event, "properties", None) or {})
    if getattr(event, "gclid", None):
        extra_props["gclid"] = event.gclid
    if getattr(event, "ga_client_id", None):
        extra_props["ga_client_id"] = event.ga_client_id
    if getattr(event, "fbclid", None):
        extra_props["fbclid"] = event.fbclid

    consent_analytics, consent_advertising = extract_consent(event)
    return {
        "event_id": getattr(event, "event_id", None),
        "event_type": _EVENT_TYPE_MAP.get(event.event_name, event.event_name),
        "session_id": getattr(event, "session_id", None),
        "visitor_cookie_id": getattr(event, "visitor_cookie_id", None),
        "url": getattr(event, "url", None),
        "referrer": getattr(event, "referrer", None),
        "utm_source": getattr(event, "utm_source", None),
        "utm_medium": getattr(event, "utm_medium", None),
        "utm_campaign": getattr(event, "utm_campaign", None),
        "utm_content": getattr(event, "utm_content", None),
        "utm_term": getattr(event, "utm_term", None),
        "fbp": getattr(event, "fbp", None),
        "fbc": getattr(event, "fbc", None),
        "gbraid": getattr(event, "gbraid", None),
        "wbraid": getattr(event, "wbraid", None),
        "order_id": getattr(event, "order_id", None),
        "product_id": getattr(event, "product_id", None),
        "product_name": getattr(event, "product_name", None),
        "product_price": (
            getattr(event, "value", None)
            if getattr(event, "value", None) is not None
            else getattr(event, "product_price", None)
        ),
        "product_quantity": getattr(event, "product_quantity", None),
        "product_category": getattr(event, "product_category", None),
        "checkout_token": extract_checkout_token(event),
        "variant_id": getattr(event, "variant_id", None),
        "sku": getattr(event, "sku", None),
        "gclid": getattr(event, "gclid", None),
        "ga_session_id": getattr(event, "ga_session_id", None),
        "consent_analytics": consent_analytics,
        "consent_advertising": consent_advertising,
        "event_source": extract_event_source(event),
        "properties": extra_props,
        "created_at": _occurred_iso(event),
        "identity": _identity_signals(event, request_meta),
    }


def _try_ingest_single_rpc(
    sb,
    client_uuid: str,
    event,
    request_meta: Optional[dict],
    counters: dict,
    result: dict,
) -> bool:
    """Attempt single-RPC ingest (`ingest_tracking_event_v1`). Returns True on success, False to fall back."""
    from time import monotonic as _monotonic
    from .tracking_cutoff import record_rpc_fallback, record_rpc_latency

    t0 = _monotonic()
    try:
        payload = _build_rpc_event_payload(client_uuid, event, request_meta)
        resp = tracking_db(
            "db_ingest_rpc",
            sb.rpc("ingest_tracking_event_v1", {"p_client_id": client_uuid, "p_event": payload}),
        )
        duration_ms = (_monotonic() - t0) * 1000.0
        data = resp.data if resp is not None else None
        if not isinstance(data, dict) or "duplicate" not in data:
            record_rpc_fallback(client_uuid, detail="invalid_rpc_response", sb=sb)
            return False
        record_rpc_latency(client_uuid, duration_ms, sb=sb)
        if data.get("duplicate"):
            counters["events_deduplicated"] += 1
            result["status"] = "duplicate"
            return True
        if data.get("session_created"):
            counters["sessions_created"] += 1
        elif getattr(event, "session_id", None):
            counters["sessions_reused"] += 1
        id_act = data.get("identity_action")
        if id_act == "inserted":
            counters["identities_created"] += 1
        elif id_act == "updated":
            counters["identities_linked"] += 1
        _store_attribution_input(sb, client_uuid, event)
        counters["events_inserted"] += 1
        result["status"] = "accepted"
        return True
    except Exception as exc:
        logger.warning("tracking_single_rpc_fallback client=%s: %s", client_uuid, exc)
        record_rpc_fallback(client_uuid, detail=str(exc), sb=sb)
        return False


def ingest_events(sb, client_uuid: str, events: list, request_meta: Optional[dict] = None) -> dict:
    """
    Ingest a list of TrackingEventIn objects for one client.

    request_meta: {"ip": ..., "user_agent": ...} observed by the server for
    this request (stored on the identity only with advertising consent).

    Returns a dict compatible with TrackingIngestOut schema.

    Zero external writes — no Meta CAPI, no Google Enhanced Conversions,
    no Platform API mutations. Evidence storage only.
    """
    from .tracking_cutoff import is_ingest_cutoff_active, record_ingest_volume

    counters = {
        "events_received":     len(events),
        "events_inserted":     0,
        "events_deduplicated": 0,
        "events_rejected":     0,
        "sessions_created":    0,
        "sessions_reused":     0,
        "identities_created":  0,
        "identities_linked":   0,
    }
    cutoff_on, cutoff_reason = is_ingest_cutoff_active(client_uuid)
    if cutoff_on:
        counters["events_rejected"] = len(events)
        return {
            **counters,
            "ingest_cutoff": True,
            "cutoff_reason": cutoff_reason,
            "results": [
                {
                    "event_id": getattr(ev, "event_id", None) or "?",
                    "status": "rejected",
                    "reason": f"tracking_ingest_auto_cutoff:{cutoff_reason}",
                }
                for ev in events
            ],
        }
    record_ingest_volume(client_uuid, len(events))
    results: list[dict] = []
    pending: list[tuple[dict, dict]] = []
    queued: dict[str, dict] = {}
    repeated: list[tuple[dict, dict]] = []
    valid_events = []

    for event in events:
        eid = getattr(event, "event_id", None) or "?"

        # 1. Validate
        with ingest_stage("tracking", "validation"):
            ok, reason = validate_event(event)
        if not ok:
            counters["events_rejected"] += 1
            results.append({"event_id": eid, "status": "rejected", "reason": reason})
            continue
        result = {"event_id": eid}
        results.append(result)
        valid_events.append((event, result))

    if len(valid_events) == 1 and _is_single_rpc_enabled(sb, client_uuid):
        ev0, res0 = valid_events[0]
        if _try_ingest_single_rpc(sb, client_uuid, ev0, request_meta, counters, res0):
            return {**counters, "results": results}

    checked, existing = _batch_duplicates(sb, client_uuid, [event for event, _ in valid_events])
    for event, result in valid_events:
        eid = event.event_id
        if eid in queued:
            repeated.append((result, queued[eid]))
            continue
        if eid in existing or (eid not in checked and _check_duplicate(sb, client_uuid, eid)):
            counters["events_deduplicated"] += 1
            result["status"] = "duplicate"
            continue

        # 3. Session resolution (first-touch preserved)
        session_created = _resolve_session(sb, client_uuid, event)
        if session_created:
            counters["sessions_created"] += 1
        elif getattr(event, "session_id", None):
            counters["sessions_reused"] += 1

        # 4. Identity resolution (deterministic, no cross-client)
        id_created, id_linked = _resolve_identity(sb, client_uuid, event, request_meta)
        if id_created:
            counters["identities_created"] += 1
        elif id_linked:
            counters["identities_linked"] += 1

        # 5. Attribution input (purchase only, first-touch wins)
        _store_attribution_input(sb, client_uuid, event)

        # 6. Insert tracking event
        extra_props: dict = dict(getattr(event, "properties", None) or {})
        if getattr(event, "gclid", None):
            extra_props["gclid"] = event.gclid
        if getattr(event, "ga_client_id", None):
            extra_props["ga_client_id"] = event.ga_client_id
        if getattr(event, "fbclid", None):
            extra_props["fbclid"] = event.fbclid

        consent_analytics, consent_advertising = extract_consent(event)
        v43_fields = {
            "checkout_token":      extract_checkout_token(event),
            "variant_id":          getattr(event, "variant_id", None),
            "sku":                 getattr(event, "sku", None),
            "gclid":               getattr(event, "gclid", None),
            "ga_session_id":       getattr(event, "ga_session_id", None),
            "consent_analytics":   consent_analytics,
            "consent_advertising": consent_advertising,
            "event_source":        extract_event_source(event),
        }

        row = {
            **v43_fields,
            "client_id":        client_uuid,
            "event_id":         eid,
            "event_type":       _EVENT_TYPE_MAP.get(event.event_name, event.event_name),
            "session_id":       getattr(event, "session_id", None),
            "visitor_cookie_id": getattr(event, "visitor_cookie_id", None),
            "url":              getattr(event, "url", None),
            "referrer":         getattr(event, "referrer", None),
            "utm_source":       getattr(event, "utm_source", None),
            "utm_medium":       getattr(event, "utm_medium", None),
            "utm_campaign":     getattr(event, "utm_campaign", None),
            "utm_content":      getattr(event, "utm_content", None),
            "utm_term":         getattr(event, "utm_term", None),
            "fbp":              getattr(event, "fbp", None),
            "fbc":              getattr(event, "fbc", None),
            "gbraid":           getattr(event, "gbraid", None),
            "wbraid":           getattr(event, "wbraid", None),
            "order_id":         getattr(event, "order_id", None),
            "product_id":       getattr(event, "product_id", None),
            "product_name":     getattr(event, "product_name", None),
            "product_price":    (
                getattr(event, "value", None)
                if getattr(event, "value", None) is not None
                else getattr(event, "product_price", None)
            ),
            "product_quantity": getattr(event, "product_quantity", None),
            "product_category": getattr(event, "product_category", None),
            "properties":       extra_props,
            "created_at":       _occurred_iso(event),
        }
        pending.append((row, result))
        queued[eid] = result

    def write(rows):
        payload = rows[0] if len(rows) == 1 else rows
        return tracking_db("db_events_insert", sb.table("tracking_events").insert(payload))

    def persist(batch):
        try:
            write([row for row, _ in batch])
        except Exception as exc:
            if _missing_column_error(exc, _V43_EVENT_COLUMNS):
                legacy = [{k: v for k, v in row.items() if k not in _V43_EVENT_COLUMNS} for row, _ in batch]
                write(legacy)
            else:
                raise

    if pending:
        try:
            persist(pending)
        except Exception as batch_error:
            # An atomic batch error can be a single bad row or a concurrent
            # duplicate. Isolate rows so unrelated events can still be accepted.
            for row, result in pending:
                try:
                    sqlstate = str(getattr(batch_error, "code", ""))
                    if len(pending) == 1 or not sqlstate.startswith(("22", "23")):
                        raise batch_error
                    persist([(row, result)])
                except Exception as exc:
                    if getattr(exc, "code", None) == "23505" and _check_duplicate(sb, client_uuid, row["event_id"]):
                        counters["events_deduplicated"] += 1
                        result["status"] = "duplicate"
                    else:
                        logger.warning("tracking_event_insert_failed")
                        counters["events_rejected"] += 1
                        result.update(status="rejected", reason="insert_failed")
                else:
                    counters["events_inserted"] += 1
                    result["status"] = "accepted"
        else:
            for _, result in pending:
                result["status"] = "accepted"
            counters["events_inserted"] += len(pending)

    for result, original in repeated:
        if original["status"] == "rejected":
            result.update(status="rejected", reason=original["reason"])
            counters["events_rejected"] += 1
        else:
            result["status"] = "duplicate"
            counters["events_deduplicated"] += 1

    logger.info("tracking_ingest_summary received=%d inserted=%d duplicate=%d rejected=%d",
                counters["events_received"], counters["events_inserted"],
                counters["events_deduplicated"], counters["events_rejected"])
    return {**counters, "results": results}

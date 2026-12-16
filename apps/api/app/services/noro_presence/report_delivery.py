"""Durable human decisions for exact AI Presence report versions."""

from datetime import datetime, timezone
from hashlib import sha256
import json

from ...database import paginate_query


_LEDGER = "presence_report_delivery"


def report_version(payload: dict) -> str:
    content = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(content.encode("utf-8")).hexdigest()


def is_approved(sb, client_id: str, version: str) -> bool:
    rows = paginate_query(
        lambda: sb.table("audit_log").select("new_data").eq("table_name", _LEDGER)
        .eq("row_id", client_id).order("changed_at", desc=True).order("id", desc=True),
        order_by=None, page_size=1, max_pages=1,
    )
    decision = (rows[0].get("new_data") or {}) if rows else {}
    return decision.get("version") == version and decision.get("approved") is True


def record_decision(sb, client_id: str, version: str, approved: bool, actor: str | None) -> None:
    result = sb.table("audit_log").insert({
        "table_name": _LEDGER,
        "op": "INSERT",
        "row_id": client_id,
        "actor": actor,
        "new_data": {"version": version, "approved": approved},
        "changed_at": datetime.now(timezone.utc).isoformat(),
    }).execute()
    if not result.data:
        raise RuntimeError("Presence delivery decision was not persisted")

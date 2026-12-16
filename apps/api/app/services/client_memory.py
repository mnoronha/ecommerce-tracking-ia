"""Agency-owned decisions and context. The portal has no memory scope."""

import re
from datetime import date, datetime, timezone
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import BaseModel, Field, model_validator

from ..database import paginate_query
from .ai_visibility_collector import redact_pii

_CPF = re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b")
_FIELDS = "id,client_id,type,scope,scope_key,text,reason,valid_from,valid_until,source,obsidian_link,notion_page_id,claim_status,created_at,updated_at,expired_at"


class ClientMemoryInput(BaseModel):
    type: Literal["decision", "restriction", "seasonality", "learning", "concorrente"]
    scope: Literal["account", "campaign", "category", "product", "rule"]
    scope_key: str | None = Field(default=None, max_length=180)
    text: str = Field(min_length=1, max_length=800)
    reason: str = Field(min_length=1, max_length=800)
    valid_from: date
    valid_until: date | None = None
    source: Literal["team", "dismissal", "agency_os", "notion"] = "team"
    obsidian_link: str | None = Field(default=None, max_length=400)
    notion_page_id: str | None = Field(default=None, max_length=120)
    claim_status: Literal["approved", "blocked"] | None = None

    @model_validator(mode="after")
    def validate_entry(self):
        self.text, self.reason = self.text.strip(), self.reason.strip()
        self.scope_key = (self.scope_key or "").strip() or None
        if not self.text or not self.reason:
            raise ValueError("Text and reason are required")
        if (self.scope == "account") != (self.scope_key is None):
            raise ValueError("Scope key must match the scope")
        if self.valid_until and self.valid_until < self.valid_from:
            raise ValueError("Validity dates are reversed")
        for value in (self.text, self.reason, self.scope_key, self.obsidian_link):
            if value and (redact_pii(value) != value or _CPF.search(value)):
                raise ValueError("Consumer identifiers are not allowed")
        if self.obsidian_link and not self.obsidian_link.startswith("obsidian://"):
            raise ValueError("Use an Obsidian link")
        return self


def list_memory(sb, client_id: str, include_expired: bool = False) -> list[dict]:
    today = datetime.now(ZoneInfo("America/Sao_Paulo")).date().isoformat()

    def query():
        builder = sb.table("client_memory").select(_FIELDS).eq("client_id", client_id)
        if include_expired:
            return builder
        return builder.is_("expired_at", "null").lte("valid_from", today).or_(f"valid_until.is.null,valid_until.gte.{today}")

    return paginate_query(query)


def save_memory(sb, client_id: str, body: ClientMemoryInput, actor: str | None, memory_id: UUID | None = None) -> dict:
    row = body.model_dump(mode="json")
    row["updated_at"] = datetime.now(timezone.utc).isoformat()
    table = sb.table("client_memory")
    if memory_id is None:
        row.update(client_id=client_id, created_by=actor)
        result = table.insert(row).execute()
    else:
        result = table.update(row).eq("client_id", client_id).eq("id", str(memory_id)).execute()
    if not result.data:
        raise HTTPException(404, "Memory item not found")
    return result.data[0]


def expire_memory(sb, client_id: str, memory_id: UUID) -> dict:
    now = datetime.now(timezone.utc).isoformat()
    result = (
        sb.table("client_memory").update({"expired_at": now, "updated_at": now})
        .eq("client_id", client_id).eq("id", str(memory_id)).is_("expired_at", "null").execute()
    )
    if result.data:
        return result.data[0]
    existing = paginate_query(
        lambda: sb.table("client_memory").select(_FIELDS)
        .eq("client_id", client_id).eq("id", str(memory_id)),
        max_pages=1,
    )
    if existing:
        return existing[0]
    raise HTTPException(404, "Memory item not found")


def check_text_against_blocked_claims(
    text: str | None,
    memory_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Return blocked claim memories whose pattern/text matches `text` (case-insensitive)."""
    if not text or not str(text).strip():
        return []
    low = str(text).lower()
    hits: list[dict[str, Any]] = []
    for mem in memory_rows:
        if str(mem.get("claim_status") or "").lower() != "blocked":
            continue
        candidate_terms: list[str] = []
        raw_text = str(mem.get("text") or "").strip()
        head = raw_text.split("—")[0].split("(")[0].strip()
        if len(head) >= 4:
            candidate_terms.append(head.lower())
        scope_key = str(mem.get("scope_key") or "").strip()
        if len(scope_key) >= 4:
            candidate_terms.append(scope_key.lower())
        if any(term in low for term in candidate_terms):
            hits.append({
                "id": mem.get("id"),
                "text": mem.get("text"),
                "reason": mem.get("reason"),
                "notion_page_id": mem.get("notion_page_id"),
            })
    return hits

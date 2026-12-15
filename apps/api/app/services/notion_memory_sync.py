"""Read-only Notion -> client_memory synchronizer + initial 8 approved records.

Reads from Notion databases (NEVER writes to Notion):
  - NOROLABS — CLIENT TRUTH: CLIENTS, CLAIMS
  - NoroLabs Agency OS: Clients, Client Facts, Client Targets, Claims
Maps:
  - Client Facts -> `type='learning'`, `source='notion'`
  - CLAIMS / Claims -> `claim_status='approved'|'blocked'` (`type='restriction'` when blocked)
  - Client Targets -> `type='decision'`, `source='notion'`, period `valid_from..valid_until`
Preserves `notion_page_id` as origin and strips PII via `app.core.pii.redact_pii`.
"""

from __future__ import annotations

import logging
import os
from datetime import date
from typing import Any, Optional

import httpx

from .ai_visibility_collector import redact_pii
from ..database import get_supabase, paginate_query

logger = logging.getLogger(__name__)

_NOTION_API = "https://api.notion.com/v1"
_NOTION_VERSION = "2022-06-28"

NOTION_DBS = {
    "agency_clients": "ecf4bce0-9fde-4819-a9b3-2fc3eb2050ae",
    "truth_clients": "ee47161d-ad08-4313-aaaf-41d4f41bb523",
    "client_facts": "2545de37-7d50-4e79-a143-eebbe05101a5",
    "agency_claims": "4628ea20-8f6b-4b51-a050-7197b7f2dbbf",
    "truth_claims": "42315585-1b8f-43f9-aa92-51f0bff66710",
    "client_targets": "a97ffe15-acb6-4886-a009-d7528cb960c5",
}

INITIAL_APPROVED_MEMORIES: list[dict[str, str]] = [
    # LK Sneakers (4)
    {
        "client_slug": "lk-sneakers",
        "type": "decision",
        "scope": "account",
        "text": "Loja física / POS: operação possui vendas presenciais além do e-commerce.",
        "reason": "MER online considera todo investimento em mídia, inclusive campanhas que geram tráfego para loja física.",
    },
    {
        "client_slug": "lk-sneakers",
        "type": "restriction",
        "scope": "account",
        "text": "Simprosys gerencia o feed principal e custom labels no Google Merchant.",
        "reason": "Alterações de custom_label devem ir via feed suplementar ou regra de atributo no Merchant para não serem sobrescritas pela Simprosys.",
    },
    {
        "client_slug": "lk-sneakers",
        "type": "learning",
        "scope": "category",
        "scope_key": "tenis",
        "text": "Grade normal em tênis: numerações principais (36–43) definem viabilidade de anúncio.",
        "reason": "Produtos com tamanhos principais esgotados devem ser excluídos de campanhas PMax de escalonamento (OP-01).",
    },
    {
        "client_slug": "lk-sneakers",
        "type": "restriction",
        "scope": "account",
        "text": "Webhook de terceiro (fulfillment/ERP) não deve criar pedidos nem sobrescrever dados financeiros.",
        "reason": "Histórico de pedidos fantasma originados por webhook de fulfillment sem financial_status.",
    },
    # Enutri (4)
    {
        "client_slug": "enutri",
        "type": "learning",
        "scope": "account",
        "text": "PIX subnotificado no GA4 client-side em relação aos pedidos pagos na Shopify.",
        "reason": "Diferença estrutural de captura no checkout PIX; usar Receita v2 (Shopify) como verdade comercial e server-side como complemento.",
    },
    {
        "client_slug": "enutri",
        "type": "restriction",
        "scope": "account",
        "text": "Enteral e suplementos: proibido usar alegação de efeito terapêutico, emagrecimento ou cura (Anvisa).",
        "reason": "Conformidade regulatória Anvisa para nutrição enteral e suplementos; bloquear sugestões com alegação de efeito.",
    },
    {
        "client_slug": "enutri",
        "type": "restriction",
        "scope": "campaign",
        "scope_key": "demand gen",
        "text": "Restrições de política no Google Demand Gen para saúde e suplementos.",
        "reason": "Evitar textos ou criativos com promessas clínicas que geram reprovação de política no Demand Gen.",
    },
    {
        "client_slug": "enutri",
        "type": "restriction",
        "scope": "account",
        "text": "Frete oculto / divergência de regra de frete no Google Merchant Center.",
        "reason": "Manter configuração de frete alinhada entre Shopify e Merchant para evitar reprovação ou queda de impressão.",
    },
]


def _prop_text(props: dict[str, Any], *names: str) -> str:
    for name in names:
        p = props.get(name)
        if not isinstance(p, dict):
            continue
        ptype = p.get("type")
        if ptype == "title":
            val = "".join(x.get("plain_text", "") for x in p.get("title") or [])
            if val.strip():
                return val.strip()
        elif ptype == "rich_text":
            val = "".join(x.get("plain_text", "") for x in p.get("rich_text") or [])
            if val.strip():
                return val.strip()
        elif ptype == "select" and p.get("select"):
            val = str((p["select"] or {}).get("name") or "").strip()
            if val:
                return val
        elif ptype == "multi_select":
            vals = [str(x.get("name") or "").strip() for x in (p.get("multi_select") or []) if x.get("name")]
            if vals:
                return ", ".join(vals)
        elif ptype == "number" and p.get("number") is not None:
            return str(p["number"])
    return ""


def _prop_date(props: dict[str, Any], *names: str) -> Optional[str]:
    for name in names:
        p = props.get(name)
        if isinstance(p, dict) and p.get("type") == "date" and p.get("date"):
            start = (p["date"] or {}).get("start")
            if start:
                return str(start)[:10]
    return None


def _prop_relation_ids(props: dict[str, Any], *names: str) -> list[str]:
    for name in names:
        p = props.get(name)
        if isinstance(p, dict) and p.get("type") == "relation":
            return [str(x["id"]) for x in (p.get("relation") or []) if x.get("id")]
    return []


def _query_notion_db(api_key: str, db_id: str) -> list[dict[str, Any]]:
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Notion-Version": _NOTION_VERSION,
        "Content-Type": "application/json",
    }
    pages: list[dict[str, Any]] = []
    cursor: Optional[str] = None
    for _ in range(20):
        body: dict[str, Any] = {"page_size": 100}
        if cursor:
            body["start_cursor"] = cursor
        resp = httpx.post(f"{_NOTION_API}/databases/{db_id}/query", headers=headers, json=body, timeout=20.0)
        if resp.status_code != 200:
            logger.warning("notion_memory_sync: query %s HTTP %s", db_id, resp.status_code)
            break
        data = resp.json()
        pages.extend(data.get("results") or [])
        if not data.get("has_more"):
            break
        cursor = data.get("next_cursor")
    return pages


def _normalize_slug(raw: str) -> str:
    low = (raw or "").strip().lower()
    if "lk" in low or "sneakers" in low:
        return "lk-sneakers"
    if "enutri" in low or "e-nutri" in low:
        return "enutri"
    if "dipua" in low:
        return "dipua"
    if "tarcio" in low or "tárcio" in low or "clinica" in low or "clínica" in low:
        return "clinica-tarcio-caetano"
    if "zipper" in low:
        return "zipper-galeria"
    if "spiti" in low:
        return "spiti-auction"
    return low


def map_notion_pages_to_memory_rows(
    *,
    client_page_to_slug: dict[str, str],
    slug_to_uuid: dict[str, str],
    facts_pages: list[dict[str, Any]],
    claims_pages: list[dict[str, Any]],
    targets_pages: list[dict[str, Any]],
    today_iso: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Pure mapper from Notion pages -> `client_memory` rows (zero PII, traceable `notion_page_id`)."""
    today = today_iso or date.today().isoformat()
    out: list[dict[str, Any]] = []

    def _resolve_uuid(props: dict[str, Any]) -> Optional[str]:
        raw_slug = _prop_text(props, "client_id", "client_slug", "Client")
        if raw_slug:
            norm = _normalize_slug(raw_slug)
            if norm in slug_to_uuid:
                return slug_to_uuid[norm]
        for rel_id in _prop_relation_ids(props, "client"):
            norm = client_page_to_slug.get(rel_id)
            if norm and norm in slug_to_uuid:
                return slug_to_uuid[norm]
        return None

    for page in facts_pages:
        props = page.get("properties") or {}
        cid = _resolve_uuid(props)
        if not cid:
            continue
        title = _prop_text(props, "Fact", "fact_key")
        val = _prop_text(props, "value", "notes")
        if not title:
            continue
        text = redact_pii(f"{title}: {val}" if val and val != title else title)[:800]
        reason = redact_pii(_prop_text(props, "notes", "status") or "Sincronizado do Notion (Client Facts)")[:800]
        valid_from = _prop_date(props, "as_of") or today
        out.append({
            "client_id": cid,
            "type": "learning",
            "scope": "account",
            "scope_key": None,
            "text": text,
            "reason": reason,
            "valid_from": valid_from,
            "valid_until": None,
            "source": "notion",
            "notion_page_id": str(page["id"]),
            "claim_status": None,
        })

    for page in claims_pages:
        props = page.get("properties") or {}
        cid = _resolve_uuid(props)
        if not cid:
            continue
        claim_title = _prop_text(props, "claim_text_pt", "Claim")
        if not claim_title:
            continue
        raw_status = _prop_text(props, "claim_status", "status").lower()
        is_blocked = any(tok in raw_status for tok in ("block", "bloq", "reject", "reprov", "proib"))
        claim_status = "blocked" if is_blocked else "approved"
        reason = redact_pii(
            _prop_text(props, "blocked_reason", "notes", "evidence")
            or f"Claim ({raw_status or claim_status}) sincronizada do Notion"
        )[:800]
        valid_from = _prop_date(props, "approved_at") or today
        valid_until = _prop_date(props, "valid_until", "expires_at")
        if valid_until and valid_until < valid_from:
            valid_until = None
        out.append({
            "client_id": cid,
            "type": "restriction" if is_blocked else "learning",
            "scope": "account",
            "scope_key": None,
            "text": redact_pii(claim_title)[:800],
            "reason": reason,
            "valid_from": valid_from,
            "valid_until": valid_until,
            "source": "notion",
            "notion_page_id": str(page["id"]),
            "claim_status": claim_status,
        })

    for page in targets_pages:
        props = page.get("properties") or {}
        cid = _resolve_uuid(props)
        if not cid:
            continue
        name = _prop_text(props, "Name") or "Meta do período"
        metrics: list[str] = []
        for k, label in (
            ("revenue_target", "Receita"),
            ("roas_target", "ROAS alvo"),
            ("roas_minimum", "ROAS mín"),
            ("cpa_target", "CPA alvo"),
            ("media_budget", "Verba mídia"),
            ("google_budget", "Google"),
            ("meta_budget", "Meta"),
        ):
            v = _prop_text(props, k)
            if v:
                metrics.append(f"{label}: {v}")
        if not metrics and not _prop_text(props, "notes"):
            continue
        text = redact_pii(f"{name} — {', '.join(metrics)}" if metrics else name)[:800]
        reason = redact_pii(_prop_text(props, "notes", "status") or "Meta sincronizada do Notion (Client Targets)")[:800]
        valid_from = _prop_date(props, "period", "updated_at") or today
        valid_until = _prop_date(props, "valid_to")
        if valid_until and valid_until < valid_from:
            valid_until = None
        out.append({
            "client_id": cid,
            "type": "decision",
            "scope": "account",
            "scope_key": None,
            "text": text,
            "reason": reason,
            "valid_from": valid_from,
            "valid_until": valid_until,
            "source": "notion",
            "notion_page_id": str(page["id"]),
            "claim_status": None,
        })

    return out


def sync_notion_to_client_memory(*, sb=None, api_key: Optional[str] = None) -> dict[str, Any]:
    """Read-only Notion -> `public.client_memory` sync + idempotent seeding of 8 approved memories."""
    db = sb or get_supabase()
    token = (api_key or os.environ.get("NOTION_API_KEY") or "").strip()

    client_rows = paginate_query(
        lambda: db.table("clients").select("id, client_id").order("client_id"),
        order_by=None,
    )
    slug_to_uuid = {str(r["client_id"]): str(r["id"]) for r in client_rows if r.get("client_id")}

    notion_synced = 0
    notion_counts = {"facts": 0, "claims": 0, "targets": 0}
    if token:
        client_page_to_slug: dict[str, str] = {}
        for db_key in ("agency_clients", "truth_clients"):
            for p in _query_notion_db(token, NOTION_DBS[db_key]):
                props = p.get("properties") or {}
                raw = _prop_text(props, "client_slug", "client_id", "Name", "Client Name")
                if raw:
                    client_page_to_slug[str(p["id"])] = _normalize_slug(raw)

        facts_pages = _query_notion_db(token, NOTION_DBS["client_facts"])
        claims_pages = _query_notion_db(token, NOTION_DBS["agency_claims"]) + _query_notion_db(
            token, NOTION_DBS["truth_claims"]
        )
        targets_pages = _query_notion_db(token, NOTION_DBS["client_targets"])
        notion_counts = {"facts": len(facts_pages), "claims": len(claims_pages), "targets": len(targets_pages)}

        mapped = map_notion_pages_to_memory_rows(
            client_page_to_slug=client_page_to_slug,
            slug_to_uuid=slug_to_uuid,
            facts_pages=facts_pages,
            claims_pages=claims_pages,
            targets_pages=targets_pages,
        )
        for row in mapped:
            existing = (
                db.table("client_memory")
                .select("id")
                .eq("client_id", row["client_id"])
                .eq("notion_page_id", row["notion_page_id"])
                .limit(1)
                .execute()
            ).data or []
            if existing:
                db.table("client_memory").update(row).eq("id", existing[0]["id"]).execute()
            else:
                db.table("client_memory").insert(row).execute()
            notion_synced += 1

    # Seed the 8 approved initial memories idempotently
    seeded = 0
    today = date.today().isoformat()
    for item in INITIAL_APPROVED_MEMORIES:
        cid = slug_to_uuid.get(item["client_slug"])
        if not cid:
            continue
        existing = (
            db.table("client_memory")
            .select("id")
            .eq("client_id", cid)
            .eq("text", item["text"])
            .limit(1)
            .execute()
        ).data or []
        if not existing:
            db.table("client_memory").insert({
                "client_id": cid,
                "type": item["type"],
                "scope": item["scope"],
                "scope_key": item.get("scope_key"),
                "text": item["text"],
                "reason": item["reason"],
                "valid_from": today,
                "valid_until": None,
                "source": "agency_os",
            }).execute()
            seeded += 1

    return {
        "notion_enabled": bool(token),
        "notion_pages_read": notion_counts,
        "notion_synced": notion_synced,
        "initial_memories_seeded": seeded,
    }

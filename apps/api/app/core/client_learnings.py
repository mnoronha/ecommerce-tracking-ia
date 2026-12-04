"""
Canonical Per-Client Learnings Repository (`core_client_learnings` — Delivery 3).

Supports:
- Manual operator learning capture (`POST /agency/v1/clients/{client_id}/learnings`)
- Automatic idempotent extraction post-meeting (`extract_learnings_from_meeting`)
- Automatic idempotent extraction post-weekly/monthly canonical report (`extract_learnings_from_report`)
- Listing active learnings per client (`GET /agency/v1/clients/{client_id}/learnings`)

Idempotency:
- Every entry carries a deterministic SHA-256 `fingerprint` scoped to
  `(client_id, category, normalized_title, source_type, source_id)`.
- Re-running extraction for the same meeting or report is a safe no-op.
"""
from __future__ import annotations

import hashlib
import logging
import re
import unicodedata
from datetime import datetime, timezone
from typing import Any, Optional

logger = logging.getLogger(__name__)

VALID_LEARNING_CATEGORIES: frozenset[str] = frozenset({
    "meta", "google", "cro", "site", "criativos", "publico", "oferta", "operacao", "geral",
})
VALID_SOURCE_TYPES: frozenset[str] = frozenset({
    "manual", "meeting", "weekly_report", "monthly_report", "outcome", "learning_candidate",
})
VALID_CONFIDENCES: frozenset[str] = frozenset({"HIGH", "MEDIUM", "LOW"})

CATEGORY_LABELS: dict[str, str] = {
    "meta":      "Meta Ads",
    "google":    "Google Ads",
    "cro":       "CRO",
    "site":      "Site",
    "criativos": "Criativos",
    "publico":   "Público",
    "oferta":    "Oferta",
    "operacao":  "Operação",
    "geral":     "Geral",
}


def _norm(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", str(text or ""))
    ascii_only = "".join(c for c in decomposed if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", ascii_only.lower()).strip()


def normalize_category(raw: Optional[str]) -> str:
    val = _norm(raw or "")
    if val in VALID_LEARNING_CATEGORIES:
        return val
    if "meta" in val or "face" in val or "insta" in val:
        return "meta"
    if "google" in val or "search" in val or "pmax" in val:
        return "google"
    if "criat" in val or "anunc" in val or "video" in val:
        return "criativos"
    if "public" in val or "audien" in val:
        return "publico"
    if "ofert" in val or "cupom" in val or "preco" in val:
        return "oferta"
    if "cro" in val or "check" in val:
        return "cro"
    if "site" in val or "loja" in val or "landing" in val:
        return "site"
    if "oper" in val or "proces" in val:
        return "operacao"
    return "geral"


def normalize_source_type(raw: Optional[str]) -> str:
    val = (raw or "manual").strip().lower()
    return val if val in VALID_SOURCE_TYPES else "manual"


def normalize_confidence(raw: Optional[str]) -> str:
    val = (raw or "MEDIUM").strip().upper()
    return val if val in VALID_CONFIDENCES else "MEDIUM"


def compute_learning_fingerprint(
    client_slug: str,
    title: str,
    category: str,
    source_type: str,
    source_id: Optional[str] = None,
) -> str:
    raw = "|".join([
        client_slug.strip().lower(),
        normalize_category(category),
        normalize_source_type(source_type),
        (source_id or "").strip().lower(),
        _norm(title)[:160],
    ])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def list_client_learnings(
    db,
    client_slug: str,
    *,
    category: Optional[str] = None,
    source_type: Optional[str] = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """List active canonical learnings for `client_slug` ordered newest-first."""
    try:
        q = (
            db.table("core_client_learnings")
            .select("*")
            .eq("client_id", client_slug)
            .eq("status", "ACTIVE")
            .order("created_at", desc=True)
            .limit(limit)
        )
        if category:
            q = q.eq("category", normalize_category(category))
        if source_type:
            q = q.eq("source_type", normalize_source_type(source_type))
        res = q.execute()
        return list(res.data or [])
    except Exception as exc:
        err = str(exc).lower()
        if "core_client_learnings" in err and ("does not exist" in err or "42p01" in err):
            logger.warning("client_learnings: table core_client_learnings not migrated yet (092 pending)")
            return []
        raise


def create_client_learning(
    db,
    client_slug: str,
    *,
    title: str,
    insight: str,
    category: str = "geral",
    source_type: str = "manual",
    source_id: Optional[str] = None,
    evidence: Optional[str] = None,
    actionable_rule: Optional[str] = None,
    confidence: str = "MEDIUM",
    created_by: str = "agency_admin",
) -> tuple[dict[str, Any], bool]:
    """
    Create a canonical client learning idempotently.
    Returns `(row_dict, deduplicated: bool)`.
    """
    clean_title = (title or "").strip()[:160]
    clean_insight = (insight or "").strip()[:1200]
    if not clean_title or not clean_insight:
        raise ValueError("title and insight are required")

    cat = normalize_category(category)
    src = normalize_source_type(source_type)
    conf = normalize_confidence(confidence)
    fp = compute_learning_fingerprint(client_slug, clean_title, cat, src, source_id)

    # Idempotency pre-check
    try:
        existing = (
            db.table("core_client_learnings")
            .select("*")
            .eq("client_id", client_slug)
            .eq("fingerprint", fp)
            .maybe_single()
            .execute()
        )
        row = existing.data if existing else None
        if isinstance(row, list):
            row = row[0] if row else None
        if row:
            return row, True
    except Exception as exc:
        logger.debug("client_learnings: fingerprint pre-check failed for %s: %s", client_slug, exc)

    now_iso = datetime.now(timezone.utc).isoformat()
    payload = {
        "client_id":       client_slug,
        "title":           clean_title,
        "insight":         clean_insight,
        "category":        cat,
        "source_type":     src,
        "source_id":       (str(source_id).strip() if source_id else None),
        "evidence":        (evidence.strip()[:600] if isinstance(evidence, str) and evidence.strip() else None),
        "actionable_rule": (actionable_rule.strip()[:600] if isinstance(actionable_rule, str) and actionable_rule.strip() else None),
        "confidence":      conf,
        "status":          "ACTIVE",
        "created_by":      (created_by or "agency_admin").strip() or "agency_admin",
        "fingerprint":     fp,
        "created_at":      now_iso,
        "updated_at":      now_iso,
    }

    try:
        ins = db.table("core_client_learnings").insert(payload).execute()
        created = ins.data[0] if (ins and ins.data) else None
    except Exception as exc:
        err = str(exc).lower()
        if "23505" in err or "duplicate key" in err or "unique" in err:
            retry = (
                db.table("core_client_learnings")
                .select("*")
                .eq("client_id", client_slug)
                .eq("fingerprint", fp)
                .maybe_single()
                .execute()
            )
            r_row = retry.data if retry else None
            if isinstance(r_row, list):
                r_row = r_row[0] if r_row else None
            if r_row:
                return r_row, True
        raise

    if not created:
        raise RuntimeError("core_client_learnings insert returned no data")
    return created, False


def extract_learnings_from_meeting(
    db,
    client_slug: str,
    meeting_id: str,
    analysis: dict[str, Any],
    *,
    created_by: str = "meeting_analysis",
) -> list[dict[str, Any]]:
    """
    Idempotently extract and persist client learnings from a meeting analysis.
    Uses explicit `analysis["learnings"]` when present, or falls back to
    decisions that carry a clear rationale.
    """
    candidates: list[dict[str, Any]] = []
    for item in (analysis.get("learnings") or []):
        if isinstance(item, dict) and item.get("title") and item.get("insight"):
            candidates.append(item)

    if not candidates:
        for d in (analysis.get("decisions") or [])[:3]:
            if isinstance(d, dict) and d.get("decision") and d.get("rationale"):
                candidates.append({
                    "title":           str(d["decision"])[:120],
                    "insight":         f"{d['decision']} — {d['rationale']}",
                    "category":        normalize_category(str(d["decision"])),
                    "evidence":        f"Decisão em reunião ({meeting_id[:8]})",
                    "actionable_rule": None,
                })

    saved: list[dict[str, Any]] = []
    for cand in candidates[:8]:
        try:
            row, _dedup = create_client_learning(
                db,
                client_slug,
                title=str(cand.get("title") or ""),
                insight=str(cand.get("insight") or ""),
                category=str(cand.get("category") or "geral"),
                source_type="meeting",
                source_id=meeting_id,
                evidence=cand.get("evidence"),
                actionable_rule=cand.get("actionable_rule"),
                confidence="MEDIUM",
                created_by=created_by,
            )
            saved.append(row)
        except Exception as exc:
            logger.warning("client_learnings: meeting extraction skipped for %s/%s: %s", client_slug, meeting_id, exc)
    return saved


def extract_learnings_from_report(
    db,
    client_slug: str,
    report_doc: dict[str, Any],
    *,
    created_by: str = "report_closeout",
) -> list[dict[str, Any]]:
    """
    Idempotently extract client learnings after a weekly/monthly canonical report closes.
    """
    rtype = str(report_doc.get("report_type") or "weekly").lower()
    source_type = "monthly_report" if rtype == "monthly" else "weekly_report"
    report_id = str(report_doc.get("report_id") or "")
    period_lbl = f"{report_doc.get('period_start', '')} a {report_doc.get('period_end', '')}".strip(" a")

    content = report_doc.get("content") if isinstance(report_doc.get("content"), dict) else {}
    raw_items: list[dict[str, Any]] = []

    learnings_block = content.get("learnings")
    if isinstance(learnings_block, list):
        for entry in learnings_block:
            if isinstance(entry, str) and entry.strip():
                raw_items.append({"title": entry.strip()[:120], "insight": entry.strip(), "category": normalize_category(entry)})
            elif isinstance(entry, dict):
                txt = str(entry.get("insight") or entry.get("statement") or entry.get("summary") or "").strip()
                ttl = str(entry.get("title") or txt[:100]).strip()
                if ttl and txt:
                    raw_items.append({
                        "title": ttl,
                        "insight": txt,
                        "category": normalize_category(str(entry.get("category") or entry.get("channel") or ttl)),
                        "evidence": entry.get("evidence") or (f"Relatório {rtype} ({period_lbl})" if period_lbl else None),
                        "actionable_rule": entry.get("actionable_rule") or entry.get("recommendation"),
                    })
    elif isinstance(learnings_block, dict):
        for entry in (learnings_block.get("items") or learnings_block.get("key_learnings") or []):
            if isinstance(entry, str) and entry.strip():
                raw_items.append({"title": entry.strip()[:120], "insight": entry.strip(), "category": normalize_category(entry)})
            elif isinstance(entry, dict):
                txt = str(entry.get("insight") or entry.get("statement") or "").strip()
                ttl = str(entry.get("title") or txt[:100]).strip()
                if ttl and txt:
                    raw_items.append({
                        "title": ttl,
                        "insight": txt,
                        "category": normalize_category(str(entry.get("category") or ttl)),
                        "evidence": entry.get("evidence") or (f"Relatório {rtype} ({period_lbl})" if period_lbl else None),
                        "actionable_rule": entry.get("actionable_rule"),
                    })

    # Fallback: executive_summary.key_takeaways or headline
    if not raw_items:
        exec_sum = content.get("executive_summary") if isinstance(content.get("executive_summary"), dict) else {}
        takeaways = exec_sum.get("key_takeaways") or exec_sum.get("highlights") or []
        if isinstance(takeaways, list):
            for t in takeaways[:4]:
                txt = str(t).strip() if isinstance(t, str) else str(t.get("text") or t.get("summary") or "").strip() if isinstance(t, dict) else ""
                if len(txt) >= 12:
                    raw_items.append({
                        "title": txt[:120],
                        "insight": txt,
                        "category": normalize_category(txt),
                        "evidence": f"Relatório {rtype} ({period_lbl})" if period_lbl else None,
                    })

    saved: list[dict[str, Any]] = []
    for item in raw_items[:6]:
        try:
            row, _dedup = create_client_learning(
                db,
                client_slug,
                title=item["title"],
                insight=item["insight"],
                category=item.get("category", "geral"),
                source_type=source_type,
                source_id=report_id or None,
                evidence=item.get("evidence"),
                actionable_rule=item.get("actionable_rule"),
                confidence="MEDIUM",
                created_by=created_by,
            )
            saved.append(row)
        except Exception as exc:
            logger.warning("client_learnings: report extraction skipped for %s/%s: %s", client_slug, report_id, exc)
    return saved

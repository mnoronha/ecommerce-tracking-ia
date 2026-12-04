"""
Obsidian Vault Markdown Exporter (Delivery 3).

Generates deterministic, ready-to-write Markdown files organized per client:
  Clientes/<Cliente>/Atas/<YYYY-MM-DD>-<slug>.md
  Clientes/<Cliente>/Otimizacoes.md
  Clientes/<Cliente>/Aprendizados.md
  Clientes/<Cliente>/Relatorios/<YYYY-MM-DD>-<weekly|monthly>-v<N>.md

Design guarantees:
- Pure read-only projection from Supabase Core tables (never mutates Core state).
- Safe cross-platform filenames (Windows/macOS/Linux safe — strips forbidden chars).
- Deterministic SHA-256 content hashes for zero-churn incremental local sync.
- Respects `include_internal` flag (when False, strips INTERNAL_ONLY sections
  such as `internal_risks` and `internal_agency_notes`).
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import unicodedata
from datetime import datetime, timezone
from typing import Any, Optional

from .client_learnings import CATEGORY_LABELS, list_client_learnings
from .manual_optimizations import CHANNEL_DISPLAY_LABELS
from .meeting_analysis import build_client_safe_minutes

logger = logging.getLogger(__name__)

_FORBIDDEN_FS_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _safe_folder_name(name: str) -> str:
    cleaned = _FORBIDDEN_FS_CHARS_RE.sub("", (name or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(". ")
    return cleaned[:80] or "Cliente"


def _slugify(text: str, max_len: int = 60) -> str:
    decomposed = unicodedata.normalize("NFKD", str(text or ""))
    ascii_only = "".join(c for c in decomposed if not unicodedata.combining(c))
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", ascii_only.lower()).strip("-")
    return slug[:max_len] or "item"


def _iso_date(raw: Any) -> str:
    s = str(raw or "").strip()
    if len(s) >= 10 and re.match(r"^\d{4}-\d{2}-\d{2}", s):
        return s[:10]
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _parse_jsonb(val: Any, default: Any):
    if isinstance(val, str):
        try:
            return json.loads(val)
        except Exception:
            return default
    return val if val is not None else default


def _file_entry(
    *,
    path: str,
    content: str,
    client_id: str,
    kind: str,
    updated_at: Optional[str] = None,
) -> dict[str, Any]:
    normalized = content.replace("\r\n", "\n").rstrip() + "\n"
    return {
        "path":       path,
        "content":    normalized,
        "sha256":     hashlib.sha256(normalized.encode("utf-8")).hexdigest(),
        "client_id":  client_id,
        "kind":       kind,
        "updated_at": updated_at or datetime.now(timezone.utc).isoformat(),
    }


# ── Markdown Renderers ────────────────────────────────────────────────────────

def render_meeting_markdown(
    meeting: dict[str, Any],
    summary: Optional[dict[str, Any]],
    *,
    client_name: str,
    include_internal: bool = True,
) -> str:
    date_str = _iso_date(meeting.get("started_at") or meeting.get("created_at"))
    title = str(meeting.get("title") or "Reunião").strip()
    slug = str(meeting.get("client_id") or "")
    minutes_status = str((summary or {}).get("minutes_status") or "DRAFT")

    lines = [
        "---",
        f'title: "{title.replace(chr(34), chr(39))}"',
        f"client_id: {slug}",
        f'client_name: "{client_name.replace(chr(34), chr(39))}"',
        f"date: {date_str}",
        f"meeting_id: {meeting.get('id', '')}",
        f"minutes_status: {minutes_status}",
        "type: ata-reuniao",
        "---",
        "",
        f"# {title}",
        "",
        f"- **Cliente:** {client_name} (`{slug}`)",
        f"- **Data:** {date_str}",
        f"- **Status da Ata:** `{minutes_status}`",
    ]

    participants = _parse_jsonb(meeting.get("participants"), [])
    part_names = [
        str(p.get("name") or "").strip()
        for p in participants
        if isinstance(p, dict) and str(p.get("name") or "").strip()
    ]
    if part_names:
        lines.append(f"- **Participantes:** {', '.join(part_names)}")
    lines.append("")

    if not summary:
        lines += ["_Reunião ainda sem resumo estruturado._", ""]
        return "\n".join(lines)

    safe = build_client_safe_minutes(summary)

    if safe["client_summary"]:
        lines += ["## Resumo Executivo (CLIENT_SAFE)", "", safe["client_summary"], ""]

    if safe["decisions"]:
        lines += ["## Decisões", ""]
        for d in safe["decisions"]:
            meta = []
            if d.get("owner"):
                meta.append(f"Responsável: {d['owner']}")
            if d.get("rationale"):
                meta.append(d["rationale"])
            suffix = f" _({' · '.join(meta)})_" if meta else ""
            lines.append(f"- **{d['decision']}**{suffix}")
        lines.append("")

    steps = list(safe["commitments"])
    for f in safe["follow_ups"]:
        steps.append({"what": f["action"], "who": f.get("owner"), "due_date": f.get("due_date")})

    if steps:
        lines += ["## Próximos Passos", ""]
        for s in steps:
            who = f" ({s['who']})" if s.get("who") else ""
            due = f" · prazo `{s['due_date']}`" if s.get("due_date") else ""
            lines.append(f"- [ ] {s['what']}{who}{due}")
        lines.append("")

    if safe["open_questions"]:
        lines += ["## Pontos em Aberto", ""]
        for q in safe["open_questions"]:
            lines.append(f"- {q}")
        lines.append("")

    if include_internal:
        internal_risks = _parse_jsonb(summary.get("internal_risks"), None)
        if internal_risks is None:
            internal_risks = _parse_jsonb(summary.get("risks"), [])
        internal_notes = _parse_jsonb(summary.get("internal_agency_notes"), [])

        if internal_risks or internal_notes:
            lines += [
                "---",
                "",
                "## Notas Internas da Agência (INTERNAL_ONLY)",
                "",
                "> ⚠️ Conteúdo interno da agência — **nunca enviar ao cliente**.",
                "",
            ]
            if internal_risks:
                lines += ["### Riscos Internos", ""]
                for r in internal_risks:
                    if not isinstance(r, dict) or not r.get("risk"):
                        continue
                    sev = str(r.get("severity") or "MEDIUM").upper()
                    mit = f" → _{r['mitigation_suggested']}_" if r.get("mitigation_suggested") else ""
                    lines.append(f"- **[{sev}]** {r['risk']}{mit}")
                lines.append("")
            if internal_notes:
                lines += ["### Observações Internas", ""]
                for note in internal_notes:
                    txt = str(note).strip()
                    if txt:
                        lines.append(f"- {txt}")
                lines.append("")

    return "\n".join(lines)


def render_optimizations_markdown(
    client_slug: str,
    client_name: str,
    changes: list[dict[str, Any]],
) -> str:
    now_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    lines = [
        "---",
        f'title: "Otimizações — {client_name}"',
        f"client_id: {client_slug}",
        f"updated_at: {now_date}",
        f"total_entries: {len(changes)}",
        "type: otimizacoes",
        "---",
        "",
        f"# Otimizações Manuais — {client_name}",
        "",
    ]

    if not changes:
        lines += ["_Nenhuma otimização manual registrada até o momento._", ""]
        return "\n".join(lines)

    for ch in changes:
        dt = _iso_date(ch.get("occurred_at") or ch.get("created_at"))
        channel = str(ch.get("channel") or "geral").lower()
        ch_lbl = CHANNEL_DISPLAY_LABELS.get(channel, channel.upper())
        ctype = str(ch.get("change_type") or "OTHER")
        desc = str(ch.get("description") or ch.get("entity_name_at_time") or "").strip()
        reason = str(ch.get("reason") or "").strip()
        author = str(ch.get("reported_by") or "").strip()

        lines.append(f"### {dt} · {ch_lbl} (`{ctype}`)")
        lines.append(f"- **Ação:** {desc}")
        if reason:
            lines.append(f"- **Motivo / Hipótese:** {reason}")
        if author:
            lines.append(f"- **Responsável:** {author}")
        lines.append(f"- **ID:** `{ch.get('id', '')}`")
        lines.append("")

    return "\n".join(lines)


def render_learnings_markdown(
    client_slug: str,
    client_name: str,
    learnings: list[dict[str, Any]],
    knowledge_rows: list[dict[str, Any]],
) -> str:
    now_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    total = len(learnings) + len(knowledge_rows)
    lines = [
        "---",
        f'title: "Aprendizados — {client_name}"',
        f"client_id: {client_slug}",
        f"updated_at: {now_date}",
        f"total_entries: {total}",
        "type: aprendizados",
        "---",
        "",
        f"# Aprendizados Institucionais — {client_name}",
        "",
    ]

    if total == 0:
        lines += ["_Nenhum aprendizado registrado até o momento._", ""]
        return "\n".join(lines)

    # Group canonical client learnings by category
    grouped: dict[str, list[dict[str, Any]]] = {}
    for item in learnings:
        cat = str(item.get("category") or "geral").lower()
        grouped.setdefault(cat, []).append(item)

    for cat in sorted(grouped.keys()):
        cat_label = CATEGORY_LABELS.get(cat, cat.title())
        lines += [f"## {cat_label}", ""]
        for item in grouped[cat]:
            dt = _iso_date(item.get("created_at"))
            conf = str(item.get("confidence") or "MEDIUM").upper()
            src = str(item.get("source_type") or "manual")
            lines.append(f"### {item.get('title', 'Aprendizado')}")
            lines.append(f"- **Data:** {dt} · **Origem:** `{src}` · **Confiança:** `{conf}`")
            lines.append(f"- **Insight:** {item.get('insight', '')}")
            if item.get("evidence"):
                lines.append(f"- **Evidência:** {item['evidence']}")
            if item.get("actionable_rule"):
                lines.append(f"- **Como aplicar:** {item['actionable_rule']}")
            lines.append("")

    if knowledge_rows:
        lines += ["## Conhecimento Promovido (Agency Knowledge)", ""]
        for k in knowledge_rows:
            lines.append(f"### {k.get('title', 'Conhecimento')}")
            lines.append(f"- **Statement:** {k.get('statement', '')}")
            if k.get("when_to_apply"):
                lines.append(f"- **Quando aplicar:** {k['when_to_apply']}")
            if k.get("when_not_to_apply"):
                lines.append(f"- **Quando NÃO aplicar:** {k['when_not_to_apply']}")
            lines.append("")

    return "\n".join(lines)


def render_report_markdown(
    report_doc: dict[str, Any],
    *,
    client_name: str,
    include_internal: bool = True,
) -> str:
    slug = str(report_doc.get("client_id") or "")
    rtype = str(report_doc.get("report_type") or "weekly").lower()
    rtype_lbl = "Mensal" if rtype == "monthly" else "Semanal"
    p_start = str(report_doc.get("period_start") or "")
    p_end = str(report_doc.get("period_end") or "")
    version = report_doc.get("version", 1)
    status = str(report_doc.get("status") or "DRAFT")
    content = report_doc.get("content") if isinstance(report_doc.get("content"), dict) else {}

    lines = [
        "---",
        f'title: "Relatório {rtype_lbl} — {client_name} ({p_start} a {p_end})"',
        f"client_id: {slug}",
        f"report_id: {report_doc.get('report_id', '')}",
        f"report_type: {rtype}",
        f"version: {version}",
        f"status: {status}",
        f"period_start: {p_start}",
        f"period_end: {p_end}",
        "type: relatorio-canonico",
        "---",
        "",
        f"# Relatório {rtype_lbl} — {client_name}",
        "",
        f"- **Período:** {p_start} a {p_end}",
        f"- **Versão:** v{version} · **Status:** `{status}`",
        "",
    ]

    exec_sum = content.get("executive_summary")
    if isinstance(exec_sum, dict):
        headline = str(exec_sum.get("headline") or exec_sum.get("summary") or "").strip()
        narrative = str(exec_sum.get("narrative") or exec_sum.get("overview") or "").strip()
        if headline or narrative:
            lines += ["## Resumo Executivo", ""]
            if headline:
                lines.append(f"**{headline}**")
                lines.append("")
            if narrative and narrative != headline:
                lines.append(narrative)
                lines.append("")
    elif isinstance(exec_sum, str) and exec_sum.strip():
        lines += ["## Resumo Executivo", "", exec_sum.strip(), ""]

    facts = content.get("facts")
    if isinstance(facts, list) and facts:
        lines += ["## Principais Métricas", ""]
        for f in facts[:12]:
            if not isinstance(f, dict):
                continue
            key = str(f.get("label") or f.get("metric_key") or "").strip()
            val = f.get("value")
            if key and val is not None:
                unit = f.get("currency") or f.get("unit") or ""
                lines.append(f"- **{key}:** {val} {unit}".rstrip())
        lines.append("")

    recs = content.get("recommendations")
    if isinstance(recs, list) and recs:
        lines += ["## Recomendações", ""]
        for rec in recs[:8]:
            if isinstance(rec, str) and rec.strip():
                lines.append(f"- {rec.strip()}")
            elif isinstance(rec, dict):
                ttl = str(rec.get("title") or rec.get("action") or "").strip()
                rat = str(rec.get("rationale") or "").strip()
                if ttl:
                    lines.append(f"- **{ttl}**" + (f" — {rat}" if rat else ""))
        lines.append("")

    if include_internal:
        internal_notes = report_doc.get("internal_agency_notes") or []
        if isinstance(internal_notes, list) and internal_notes:
            lines += ["---", "", "## Notas Internas da Agência (INTERNAL_ONLY)", ""]
            for note in internal_notes:
                if isinstance(note, str) and note.strip():
                    lines.append(f"- {note.strip()}")
                elif isinstance(note, dict):
                    txt = str(note.get("message") or note.get("note") or note.get("text") or "").strip()
                    if txt:
                        lines.append(f"- {txt}")
            lines.append("")

    return "\n".join(lines)


# ── Main Export Orchestrator ──────────────────────────────────────────────────

def export_obsidian_vault(
    db,
    *,
    client_id: Optional[str] = None,
    include_internal: bool = True,
    since: Optional[str] = None,
) -> dict[str, Any]:
    """
    Build the full Obsidian Markdown file payload for 1 client or all active clients.
    Returns dict matching `ObsidianExportOut`.
    """
    # 1. Load target clients
    cq = db.table("clients").select("id, client_id, pixel_id, name, is_active").not_.is_("client_id", "null")
    if client_id:
        cq = cq.eq("client_id", client_id)
    else:
        cq = cq.eq("is_active", True)
    clients = list((cq.execute().data or []))

    files: list[dict[str, Any]] = []
    clients_exported: list[str] = []

    for c in clients:
        slug = str(c.get("client_id") or "").strip()
        if not slug:
            continue
        client_uuid = str(c.get("id") or "")
        client_name = str(c.get("name") or slug).strip()
        folder = _safe_folder_name(client_name)
        clients_exported.append(slug)

        # A. Atas de Reunião → Clientes/<Cliente>/Atas/<YYYY-MM-DD>-<slug>.md
        try:
            mq = (
                db.table("core_meetings")
                .select("*")
                .eq("client_id", slug)
                .order("started_at", desc=True)
                .limit(50)
            )
            if since:
                mq = mq.gte("created_at", since)
            meetings = list(mq.execute().data or [])
        except Exception as exc:
            logger.warning("obsidian_export: meetings load failed for %s: %s", slug, exc)
            meetings = []

        summaries_by_mid: dict[str, dict[str, Any]] = {}
        if meetings:
            mids = [str(m["id"]) for m in meetings if m.get("id")]
            try:
                s_res = (
                    db.table("core_meeting_summaries")
                    .select("*")
                    .in_("meeting_id", mids)
                    .order("created_at", desc=True)
                    .execute()
                )
                for srow in (s_res.data or []):
                    mid = str(srow.get("meeting_id") or "")
                    if mid and mid not in summaries_by_mid:
                        summaries_by_mid[mid] = srow
            except Exception as exc:
                logger.warning("obsidian_export: summaries load failed for %s: %s", slug, exc)

        used_ata_paths: set[str] = set()
        for m in meetings:
            mid = str(m.get("id") or "")
            dt = _iso_date(m.get("started_at") or m.get("created_at"))
            title_slug = _slugify(str(m.get("title") or "reuniao"))
            base_path = f"Clientes/{folder}/Atas/{dt}-{title_slug}.md"
            path = base_path if base_path not in used_ata_paths else f"Clientes/{folder}/Atas/{dt}-{title_slug}-{mid[:6]}.md"
            used_ata_paths.add(path)
            md = render_meeting_markdown(
                m,
                summaries_by_mid.get(mid),
                client_name=client_name,
                include_internal=include_internal,
            )
            files.append(_file_entry(
                path=path,
                content=md,
                client_id=slug,
                kind="meeting_minutes",
                updated_at=str(m.get("updated_at") or m.get("created_at") or ""),
            ))

        # B. Otimizações Manuais → Clientes/<Cliente>/Otimizacoes.md
        try:
            oq = (
                db.table("core_change_log")
                .select("*")
                .eq("client_id", slug)
                .in_("source", ["MANUAL", "HUMAN"])
                .order("occurred_at", desc=True)
                .limit(200)
            )
            if since:
                oq = oq.gte("occurred_at", since)
            changes = list(oq.execute().data or [])
        except Exception as exc:
            logger.warning("obsidian_export: change_log load failed for %s: %s", slug, exc)
            changes = []

        opt_md = render_optimizations_markdown(slug, client_name, changes)
        files.append(_file_entry(
            path=f"Clientes/{folder}/Otimizacoes.md",
            content=opt_md,
            client_id=slug,
            kind="optimizations",
            updated_at=str(changes[0].get("occurred_at")) if changes else None,
        ))

        # C. Aprendizados → Clientes/<Cliente>/Aprendizados.md
        learnings = list_client_learnings(db, slug, limit=200)
        knowledge_rows: list[dict[str, Any]] = []
        if client_uuid:
            try:
                k_res = (
                    db.table("core_agency_knowledge")
                    .select("title, statement, when_to_apply, when_not_to_apply, created_at")
                    .eq("client_id", client_uuid)
                    .order("created_at", desc=True)
                    .limit(50)
                    .execute()
                )
                knowledge_rows = list(k_res.data or [])
            except Exception:
                knowledge_rows = []

        learn_md = render_learnings_markdown(slug, client_name, learnings, knowledge_rows)
        files.append(_file_entry(
            path=f"Clientes/{folder}/Aprendizados.md",
            content=learn_md,
            client_id=slug,
            kind="learnings",
            updated_at=str(learnings[0].get("updated_at") or learnings[0].get("created_at")) if learnings else None,
        ))

        # D. Relatórios Canônicos → Clientes/<Cliente>/Relatorios/<YYYY-MM-DD>-<type>-v<N>.md
        try:
            r_res = (
                db.table("core_canonical_report_records")
                .select("entity_key, document, updated_at")
                .like("entity_key", "report:%")
                .order("updated_at", desc=True)
                .limit(200)
                .execute()
            )
            report_docs: list[dict[str, Any]] = []
            for rec in (r_res.data or []):
                doc = _parse_jsonb(rec.get("document"), {})
                if isinstance(doc, dict) and doc.get("client_id") == slug and doc.get("status") != "SUPERSEDED":
                    if since and str(doc.get("generated_at") or "") < since:
                        continue
                    report_docs.append(doc)
        except Exception as exc:
            logger.warning("obsidian_export: reports load failed for %s: %s", slug, exc)
            report_docs = []

        for doc in report_docs[:24]:
            p_end = _iso_date(doc.get("period_end") or doc.get("generated_at"))
            rtype = str(doc.get("report_type") or "weekly").lower()
            ver = doc.get("version", 1)
            r_path = f"Clientes/{folder}/Relatorios/{p_end}-{rtype}-v{ver}.md"
            r_md = render_report_markdown(
                doc,
                client_name=client_name,
                include_internal=include_internal,
            )
            files.append(_file_entry(
                path=r_path,
                content=r_md,
                client_id=slug,
                kind="report",
                updated_at=str(doc.get("published_at") or doc.get("generated_at") or ""),
            ))

    return {
        "generated_at":     datetime.now(timezone.utc).isoformat(),
        "clients_exported": clients_exported,
        "file_count":       len(files),
        "files":            files,
    }

"""
CLIENT_SAFE Meeting Minutes HTML Renderer & Idempotent Approval/Send Service (Delivery 3).

Strict Security & Audience Guardrails:
- `render_meeting_minutes_html()` projects ONLY `CLIENT_SAFE` fields via
  `build_client_safe_minutes()` (`client_summary`, `decisions`, `commitments`,
  `follow_ups`, `open_questions`).
- `internal_risks`, `risks`, and `internal_agency_notes` are NEVER read or rendered
  in the HTML email — even if present in the input dict.
- Sending ALWAYS requires explicit human approval (`approved_by` / `actor` must be
  a human operator, never `hermes`, `system`, `scheduler`, or service scope names).
- Delivery is idempotent via `delivery_idempotency_key` on `core_meeting_summaries`:
  re-approving/re-sending an already-SENT minutes with the same key returns
  `replayed=True` with zero duplicate email sends.
- Delivery audit (`sent_to`) stores SHA-256 recipient hash + masked email + provider
  message ID (never logs raw customer PII).
"""
from __future__ import annotations

import hashlib
import html
import json
import logging
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from ..config import settings
from ..services import resend as resend_service
from .meeting_analysis import build_client_safe_minutes
from .report_email_transport import (
    INTERNAL_TEST_RECIPIENT,
    INTERNAL_TEST_SUBJECT_PREFIX,
)

logger = logging.getLogger(__name__)

_NON_HUMAN_ACTORS = frozenset({
    "",
    "hermes",
    "hermes_service",
    "platform_web",
    "agency_admin",
    "system",
    "scheduler",
    "automation",
})


class MinutesApprovalError(ValueError):
    """Domain validation error during meeting minutes approval/delivery."""
    def __init__(self, code: str, message: str, status_code: int = 422) -> None:
        self.code = code
        self.status_code = status_code
        super().__init__(message)


def _fmt_br_date(raw: Any) -> str:
    if not raw:
        return ""
    text = str(raw).strip()
    if len(text) >= 10:
        iso_date = text[:10]
        parts = iso_date.split("-")
        if len(parts) == 3 and all(p.isdigit() for p in parts):
            return f"{parts[2]}/{parts[1]}/{parts[0]}"
    return text


def _mask_email(email: str) -> str:
    clean = (email or "").strip().lower()
    if "@" not in clean:
        return "***"
    local, domain = clean.split("@", 1)
    prefix = local[:2] if len(local) >= 2 else local[:1]
    return f"{prefix}***@{domain}"


def _hash_email(email: str) -> str:
    return hashlib.sha256((email or "").strip().lower().encode("utf-8")).hexdigest()


def build_meeting_minutes_subject(
    meeting: dict[str, Any],
    *,
    client_name: Optional[str] = None,
    test_mode: bool = False,
) -> str:
    title = str(meeting.get("title") or "Reunião de Alinhamento").strip()
    date_lbl = _fmt_br_date(meeting.get("started_at") or meeting.get("created_at"))
    client_lbl = (client_name or meeting.get("client_id") or "").strip()
    parts = ["Ata de Reunião"]
    if client_lbl:
        parts.append(client_lbl)
    parts.append(title)
    base = " — ".join(parts)
    if date_lbl:
        base = f"{base} ({date_lbl})"
    return f"{INTERNAL_TEST_SUBJECT_PREFIX} {base}" if test_mode else base


def render_meeting_minutes_html(
    meeting: dict[str, Any],
    summary: dict[str, Any],
    *,
    client_name: Optional[str] = None,
    test_mode: bool = False,
) -> str:
    """
    Render a clean, consultative CLIENT_SAFE HTML email for a meeting.

    GUARANTEE: Strictly consumes `build_client_safe_minutes(summary)`.
    `internal_risks`, `risks`, and `internal_agency_notes` can NEVER appear in output.
    """
    safe = build_client_safe_minutes(summary)
    agency_name = html.escape(getattr(settings, "AGENCY_NAME", "") or "Norolabs")
    display_client = html.escape(str(client_name or meeting.get("client_id") or "Cliente"))
    title = html.escape(str(meeting.get("title") or "Reunião de Alinhamento"))
    date_lbl = html.escape(_fmt_br_date(meeting.get("started_at") or meeting.get("created_at")) or "—")

    # Participants: names only (avoid exposing private emails unnecessarily)
    raw_parts = meeting.get("participants") or []
    if isinstance(raw_parts, str):
        try:
            raw_parts = json.loads(raw_parts)
        except Exception:
            raw_parts = []
    participant_names = [
        html.escape(str(p.get("name") or "").strip())
        for p in raw_parts
        if isinstance(p, dict) and str(p.get("name") or "").strip()
    ]
    participants_html = (
        f'<div style="font-size:12px;color:#64748b;margin-top:6px;">'
        f'<strong>Participantes:</strong> {", ".join(participant_names)}'
        f'</div>'
        if participant_names
        else ""
    )

    test_banner = (
        '<div style="background:#fef3c7;border:1px solid #f59e0b;color:#92400e;'
        'font-size:12px;font-weight:600;padding:10px 14px;border-radius:8px;margin-bottom:18px;">'
        'TESTE INTERNO — Prévia de ata CLIENT_SAFE (não enviada ao cliente)'
        '</div>'
        if test_mode
        else ""
    )

    # Executive Summary
    summary_html = ""
    if safe["client_summary"]:
        summary_html = (
            '<div style="margin-bottom:24px;">'
            '<div style="font-size:11px;font-weight:700;letter-spacing:0.08em;text-transform:uppercase;'
            'color:#4f46e5;margin-bottom:8px;">Resumo Executivo</div>'
            f'<div style="background:#f8fafc;border-left:3px solid #4f46e5;padding:14px 16px;'
            f'border-radius:0 8px 8px 0;font-size:14px;line-height:1.65;color:#1e293b;">'
            f'{html.escape(safe["client_summary"])}'
            '</div>'
            '</div>'
        )

    # Decisions
    decisions_html = ""
    if safe["decisions"]:
        items = []
        for d in safe["decisions"]:
            dec_txt = html.escape(d["decision"])
            meta_parts = []
            if d.get("owner"):
                meta_parts.append(f'Responsável: {html.escape(d["owner"])}')
            if d.get("rationale"):
                meta_parts.append(html.escape(d["rationale"]))
            meta_html = (
                f'<div style="font-size:12px;color:#64748b;margin-top:3px;">{" · ".join(meta_parts)}</div>'
                if meta_parts
                else ""
            )
            items.append(
                f'<li style="margin-bottom:10px;line-height:1.5;color:#0f172a;font-size:14px;">'
                f'<strong>{dec_txt}</strong>{meta_html}</li>'
            )
        decisions_html = (
            '<div style="margin-bottom:24px;">'
            '<div style="font-size:11px;font-weight:700;letter-spacing:0.08em;text-transform:uppercase;'
            'color:#4f46e5;margin-bottom:10px;">Decisões Alinhadas</div>'
            f'<ul style="margin:0;padding-left:18px;">{"".join(items)}</ul>'
            '</div>'
        )

    # Next steps (commitments + follow_ups unified cleanly)
    next_steps: list[dict[str, Optional[str]]] = []
    seen_steps: set[str] = set()
    for c in safe["commitments"]:
        key = c["what"].lower()
        if key not in seen_steps:
            seen_steps.add(key)
            next_steps.append({"what": c["what"], "who": c.get("who"), "due_date": c.get("due_date")})
    for f in safe["follow_ups"]:
        key = f["action"].lower()
        if key not in seen_steps:
            seen_steps.add(key)
            next_steps.append({"what": f["action"], "who": f.get("owner"), "due_date": f.get("due_date")})

    steps_html = ""
    if next_steps:
        rows = []
        for s in next_steps:
            what_esc = html.escape(s["what"] or "")
            who_esc = html.escape(s["who"]) if s.get("who") else "A definir"
            due_esc = html.escape(_fmt_br_date(s["due_date"])) if s.get("due_date") else "—"
            rows.append(
                '<tr>'
                f'<td style="padding:10px 12px;border-bottom:1px solid #e2e8f0;font-size:13px;color:#0f172a;">{what_esc}</td>'
                f'<td style="padding:10px 12px;border-bottom:1px solid #e2e8f0;font-size:12px;color:#475569;white-space:nowrap;">{who_esc}</td>'
                f'<td style="padding:10px 12px;border-bottom:1px solid #e2e8f0;font-size:12px;color:#475569;white-space:nowrap;">{due_esc}</td>'
                '</tr>'
            )
        steps_html = (
            '<div style="margin-bottom:24px;">'
            '<div style="font-size:11px;font-weight:700;letter-spacing:0.08em;text-transform:uppercase;'
            'color:#4f46e5;margin-bottom:10px;">Próximos Passos</div>'
            '<table style="width:100%;border-collapse:collapse;border:1px solid #e2e8f0;border-radius:8px;overflow:hidden;">'
            '<thead><tr style="background:#f8fafc;">'
            '<th style="text-align:left;padding:9px 12px;font-size:11px;text-transform:uppercase;color:#64748b;border-bottom:1px solid #e2e8f0;">Ação</th>'
            '<th style="text-align:left;padding:9px 12px;font-size:11px;text-transform:uppercase;color:#64748b;border-bottom:1px solid #e2e8f0;">Responsável</th>'
            '<th style="text-align:left;padding:9px 12px;font-size:11px;text-transform:uppercase;color:#64748b;border-bottom:1px solid #e2e8f0;">Prazo</th>'
            '</tr></thead>'
            f'<tbody>{"".join(rows)}</tbody>'
            '</table>'
            '</div>'
        )

    # Open Questions
    questions_html = ""
    if safe["open_questions"]:
        q_items = "".join(
            f'<li style="margin-bottom:6px;font-size:13px;line-height:1.5;color:#334155;">{html.escape(q)}</li>'
            for q in safe["open_questions"]
        )
        questions_html = (
            '<div style="margin-bottom:24px;">'
            '<div style="font-size:11px;font-weight:700;letter-spacing:0.08em;text-transform:uppercase;'
            'color:#4f46e5;margin-bottom:10px;">Pontos em Aberto</div>'
            f'<ul style="margin:0;padding-left:18px;">{q_items}</ul>'
            '</div>'
        )

    return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Ata de Reunião — {display_client}</title>
</head>
<body style="margin:0;padding:24px 12px;background:#f1f5f9;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;color:#0f172a;">
  <div style="max-width:640px;margin:0 auto;background:#ffffff;border-radius:12px;border:1px solid #e2e8f0;overflow:hidden;">
    <div style="background:#0f172a;padding:24px 28px;color:#ffffff;">
      <div style="font-size:11px;letter-spacing:0.12em;text-transform:uppercase;color:#818cf8;font-weight:700;margin-bottom:6px;">
        {agency_name} · Ata de Reunião
      </div>
      <h1 style="margin:0;font-size:20px;line-height:1.3;font-weight:700;color:#ffffff;">{title}</h1>
      <div style="font-size:13px;color:#cbd5e1;margin-top:6px;">
        {display_client} &middot; {date_lbl}
      </div>
    </div>
    <div style="padding:26px 28px;">
      {test_banner}
      {participants_html}
      <div style="height:16px;"></div>
      {summary_html}
      {decisions_html}
      {steps_html}
      {questions_html}
      <div style="margin-top:28px;padding-top:16px;border-top:1px solid #e2e8f0;font-size:11px;color:#94a3b8;line-height:1.5;">
        Ata preparada pela equipe {agency_name}. Caso queira complementar ou ajustar algum ponto, basta responder a este e-mail.
      </div>
    </div>
  </div>
</body>
</html>"""


def load_active_client_recipients(db, client_slug: str) -> list[dict[str, str]]:
    """Load active recipients from `core_report_delivery_settings` for `client_slug`."""
    try:
        res = (
            db.table("core_report_delivery_settings")
            .select("recipients")
            .eq("client_id", client_slug)
            .limit(1)
            .execute()
        )
        rows = res.data or []
        if not rows:
            return []
        raw_recips = rows[0].get("recipients") or []
        if isinstance(raw_recips, str):
            raw_recips = json.loads(raw_recips)
        active: list[dict[str, str]] = []
        seen: set[str] = set()
        for r in raw_recips:
            if not isinstance(r, dict):
                continue
            if r.get("active", True) is False:
                continue
            email = str(r.get("email") or "").strip().lower()
            if not email or "@" not in email or email in seen:
                continue
            seen.add(email)
            active.append({
                "name":  str(r.get("name") or email.split("@")[0]).strip(),
                "email": email,
            })
        return active
    except Exception as exc:
        logger.warning("meeting_minutes: failed loading recipients for %s: %s", client_slug, exc)
        return []


def approve_and_send_meeting_minutes(
    db,
    meeting_id: str,
    *,
    approved_by: str,
    recipients_override: Optional[list[dict[str, str]]] = None,
    test_mode: bool = False,
    idempotency_key: Optional[str] = None,
    send_fn: Optional[Callable[[str, str, str, str], tuple[bool, Optional[str], Optional[str]]]] = None,
) -> dict[str, Any]:
    """
    Human-gated approval and idempotent CLIENT_SAFE HTML email delivery for a meeting.

    Returns structured receipt dict:
      meeting_id, summary_id, client_id, minutes_status, approved_by, approved_at,
      sent_at, subject, recipients_count, sent_count, failed_count, replayed, test_mode,
      deliveries (masked + hashed audit entries), delivery_idempotency_key.
    """
    actor = (approved_by or "").strip()
    if actor.lower() in _NON_HUMAN_ACTORS:
        raise MinutesApprovalError(
            "HUMAN_ACTOR_REQUIRED",
            "Aprovação humana explícita obrigatória para aprovar e enviar a ata.",
            status_code=422,
        )

    meet_res = db.table("core_meetings").select("*").eq("id", meeting_id).limit(1).execute()
    if not (meet_res and meet_res.data):
        raise MinutesApprovalError("MEETING_NOT_FOUND", f"meeting not found: {meeting_id!r}", status_code=404)
    meeting = meet_res.data[0]
    client_slug = str(meeting.get("client_id") or "")

    sum_res = (
        db.table("core_meeting_summaries")
        .select("*")
        .eq("meeting_id", meeting_id)
        .order("created_at", desc=True)
        .limit(1)
        .execute()
    )
    if not (sum_res and sum_res.data):
        raise MinutesApprovalError(
            "SUMMARY_NOT_FOUND",
            "Esta reunião ainda não possui ata estruturada. Analise ou processe a reunião primeiro.",
            status_code=422,
        )
    summary = sum_res.data[0]
    summary_id = str(summary["id"])

    safe = build_client_safe_minutes(summary)
    if not (safe["client_summary"] or safe["decisions"] or safe["commitments"] or safe["follow_ups"]):
        raise MinutesApprovalError(
            "EMPTY_CLIENT_SAFE_MINUTES",
            "A ata não possui conteúdo CLIENT_SAFE suficiente para envio.",
            status_code=422,
        )

    # Resolve client display name
    client_name = client_slug
    try:
        c_res = db.table("clients").select("name").eq("client_id", client_slug).limit(1).execute()
        if c_res and c_res.data and c_res.data[0].get("name"):
            client_name = str(c_res.data[0]["name"])
    except Exception:
        pass

    # Resolve recipients
    if test_mode:
        target_recipients = [{"name": "Teste Interno NoroLabs", "email": INTERNAL_TEST_RECIPIENT}]
    elif recipients_override:
        target_recipients = []
        seen_override: set[str] = set()
        for r in recipients_override:
            em = str(r.get("email") or "").strip().lower()
            if em and "@" in em and em not in seen_override:
                seen_override.add(em)
                target_recipients.append({"name": str(r.get("name") or em.split("@")[0]).strip(), "email": em})
    else:
        target_recipients = load_active_client_recipients(db, client_slug)

    if not target_recipients:
        raise MinutesApprovalError(
            "NO_ACTIVE_RECIPIENTS",
            "Nenhum destinatário ativo configurado para este cliente. Configure em Configurações de Entrega ou informe os destinatários.",
            status_code=422,
        )

    recip_hashes = sorted(_hash_email(r["email"]) for r in target_recipients)
    if idempotency_key and idempotency_key.strip():
        idem = hashlib.sha256(f"meeting-minutes:{meeting_id}:{idempotency_key.strip()}".encode()).hexdigest()
    else:
        mode_tag = "test" if test_mode else "live"
        idem = hashlib.sha256(
            f"meeting-minutes:{mode_tag}:{meeting_id}:{summary_id}:{','.join(recip_hashes)}".encode()
        ).hexdigest()

    subject = build_meeting_minutes_subject(meeting, client_name=client_name, test_mode=test_mode)

    # Idempotency guard for live sends: never double-send an already-SENT minutes
    existing_status = str(summary.get("minutes_status") or "DRAFT").upper()
    existing_idem = summary.get("delivery_idempotency_key")
    if not test_mode and existing_status == "SENT":
        existing_sent_to = summary.get("sent_to") or []
        if isinstance(existing_sent_to, str):
            try:
                existing_sent_to = json.loads(existing_sent_to)
            except Exception:
                existing_sent_to = []
        return {
            "meeting_id":               meeting_id,
            "summary_id":               summary_id,
            "client_id":                client_slug,
            "minutes_status":           "SENT",
            "approved_by":              summary.get("approved_by") or actor,
            "approved_at":              summary.get("approved_at"),
            "sent_at":                  summary.get("sent_at"),
            "subject":                  subject,
            "recipients_count":         len(existing_sent_to) or len(target_recipients),
            "sent_count":               0,
            "failed_count":             0,
            "replayed":                 True,
            "test_mode":                False,
            "deliveries":               existing_sent_to,
            "delivery_idempotency_key": existing_idem or idem,
        }

    html_body = render_meeting_minutes_html(
        meeting,
        summary,
        client_name=client_name,
        test_mode=test_mode,
    )

    transport = send_fn or resend_service.send_email_tracked
    from_name = getattr(settings, "AGENCY_NAME", "") or "Norolabs"
    now_iso = datetime.now(timezone.utc).isoformat()

    deliveries: list[dict[str, Any]] = []
    sent_count = 0
    failed_count = 0

    for recip in target_recipients:
        email = recip["email"]
        ok, provider_id, err = transport(email, subject, html_body, from_name)
        if ok:
            sent_count += 1
        else:
            failed_count += 1
        deliveries.append({
            "name":                recip["name"],
            "masked_email":        _mask_email(email),
            "recipient_hash":      _hash_email(email),
            "status":              "SENT" if ok else "FAILED",
            "provider_message_id": provider_id,
            "error":               (str(err)[:200] if err else None),
            "sent_at":             now_iso if ok else None,
        })

    new_status = "SENT" if (sent_count > 0 and failed_count == 0) else ("SEND_FAILED" if sent_count == 0 else "SENT")

    # Persist approval & delivery state only for real client sends (not internal test previews)
    if not test_mode:
        update_payload = {
            "minutes_status":           new_status,
            "approved_by":              actor,
            "approved_at":              now_iso,
            "sent_at":                  now_iso if sent_count > 0 else None,
            "sent_to":                  deliveries,
            "delivery_idempotency_key": idem,
        }
        try:
            db.table("core_meeting_summaries").update(update_payload).eq("id", summary_id).execute()
        except Exception as exc:
            logger.warning(
                "meeting_minutes: audit update skipped for summary %s (migration 092 pending?): %s",
                summary_id, exc,
            )

    return {
        "meeting_id":               meeting_id,
        "summary_id":               summary_id,
        "client_id":                client_slug,
        "minutes_status":           new_status if not test_mode else existing_status,
        "approved_by":              actor,
        "approved_at":              now_iso,
        "sent_at":                  now_iso if sent_count > 0 else None,
        "subject":                  subject,
        "recipients_count":         len(target_recipients),
        "sent_count":               sent_count,
        "failed_count":             failed_count,
        "replayed":                 False,
        "test_mode":                test_mode,
        "deliveries":               deliveries,
        "delivery_idempotency_key": idem,
    }

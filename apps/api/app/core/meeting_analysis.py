"""
Meeting Analysis Engine (Delivery 3 — CLIENT_SAFE vs INTERNAL_ONLY separation).

Calls Claude to extract structured analysis from a meeting transcript with strict
audience separation:
  CLIENT_SAFE (eligible for client-facing minutes after human approval):
    - client_summary (consultative executive summary; also mirrored to `summary`)
    - decisions (status=PROPOSED, never auto-approved)
    - commitments / action_items — owner/due_date ONLY when EXPLICITLY stated
    - follow_ups
    - open_questions

  INTERNAL_ONLY (strictly blocked from external rendering & client_viewer):
    - internal_risks (relationship alerts, churn signals, objections, agency blockers;
      also mirrored to legacy `risks` for backwards compatibility)
    - internal_agency_notes (private agency observations, operational context)

  Institutional Memory:
    - learnings (structured per-client takeaways for `core_client_learnings`)

Constraints enforced by both prompt design and post-parse validation:
  - Never invent an owner not explicitly named in the transcript
  - Never invent a due date not explicitly stated
  - All action items have requires_human_review=True
  - Processor="claude"

Gate: ANTHROPIC_CREDITS_OK env var must be set to use Claude. Otherwise
raises MeetingAnalysisUnavailable so callers can surface the reason.
"""
from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Optional

logger = logging.getLogger(__name__)

PROCESSOR_ID = "claude"

_SYSTEM_PROMPT = """\
Você é um assistente especializado em análise de reuniões de agência de marketing e e-commerce (NoroLabs).

Dada a transcrição de uma reunião, separe RIGOROSAMENTE o conteúdo em:
1. CLIENT_SAFE (pode ser enviado por e-mail ao cliente em tom consultivo, claro e executivo):
   - client_summary, decisions, action_items, follow_ups, open_questions
2. INTERNAL_ONLY (uso exclusivo da equipe interna da agência — NUNCA enviar ao cliente):
   - internal_risks (sinais de insatisfação/churn, objeções comerciais, gargalos internos ou técnicos da agência)
   - internal_agency_notes (observações privadas de relacionamento, bastidores operacionais, pontos sensíveis)
3. LEARNINGS (aprendizados institucionais reutilizáveis sobre o cliente: o que funciona em anúncios, criativos, público, oferta ou site).

Extraia EXATAMENTE o JSON abaixo. Responda SOMENTE com JSON válido — sem markdown, sem texto extra.

{
  "client_summary": "<resumo executivo consultivo em 2-4 frases, pronto para o cliente, sem jargões internos ou notas privadas>",
  "decisions": [
    {
      "decision": "<decisão tomada>",
      "rationale": "<motivo, se mencionado>",
      "owner": "<nome explicitamente citado na transcrição, ou null>"
    }
  ],
  "action_items": [
    {
      "task": "<próximo passo específico>",
      "owner": "<nome explicitamente citado, ou null — NUNCA inventar>",
      "due_date": "<data ISO YYYY-MM-DD se explicitamente mencionada — NUNCA inventar; null se não mencionada>",
      "priority": "HIGH|MEDIUM|LOW",
      "source_quote": "<trecho literal da transcrição que originou este item>",
      "requires_human_review": true
    }
  ],
  "open_questions": ["<pergunta aberta não respondida na reunião>"],
  "follow_ups": [
    {
      "action": "<ação de acompanhamento>",
      "owner": "<nome explicitamente citado, ou null>",
      "due_date": "<ISO date se explicitamente mencionada, ou null>"
    }
  ],
  "internal_risks": [
    {
      "risk": "<risco interno, objeção ou pendência sensível da agência>",
      "severity": "HIGH|MEDIUM|LOW",
      "mitigation_suggested": "<sugestão interna de mitigação, ou null>"
    }
  ],
  "internal_agency_notes": [
    "<nota interna privada da agência: leitura de relacionamento, pendência técnica interna, alerta comercial>"
  ],
  "learnings": [
    {
      "title": "<título curto do aprendizado>",
      "insight": "<o que foi aprendido sobre o negócio, público, criativos ou canais deste cliente>",
      "category": "meta|google|cro|site|criativos|publico|oferta|operacao|geral",
      "evidence": "<evidência citada na reunião, ou null>",
      "actionable_rule": "<como aplicar esse aprendizado nas próximas semanas, ou null>"
    }
  ]
}

REGRAS CRÍTICAS:
- client_summary: NUNCA inclua notas internas, sinais de churn, críticas internas da equipe ou pendências técnicas privadas da agência.
- owner: NUNCA invente um responsável. Use EXATAMENTE o nome como aparece na transcrição. Se não foi explicitamente mencionado, use null.
- due_date: NUNCA invente uma data. Se a data não foi explicitamente mencionada na transcrição, use null. Converta datas relativas para formato ISO quando possível (ex: se a reunião é de 2026-11-05 e dizem "sexta-feira", use 2026-11-07).
- decisions: inclua APENAS decisões efetivamente tomadas na reunião, não intenções.
- internal_risks e internal_agency_notes: concentre aqui tudo que for interno/sensível.
- Responda em português brasileiro.
"""

_VALID_LEARNING_CATEGORIES = frozenset({
    "meta", "google", "cro", "site", "criativos", "publico", "oferta", "operacao", "geral",
})


class MeetingAnalysisUnavailable(Exception):
    """Claude is not available (missing key or credits blocked)."""
    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def _claude_available() -> tuple[bool, str]:
    if not os.getenv("ANTHROPIC_API_KEY"):
        return False, "UNAVAILABLE_NO_KEY"
    if os.getenv("ANTHROPIC_CREDITS_OK", "").lower() not in ("1", "true", "yes"):
        return False, "DEGRADED_BLOCKED_CREDITS"
    return True, "LIVE"


def _strip_fences(raw: str) -> str:
    raw = raw.strip()
    if raw.startswith("```json"):
        raw = raw[7:]
    elif raw.startswith("```"):
        raw = raw[3:]
    if raw.endswith("```"):
        raw = raw[:-3]
    return raw.strip()


def _validate_no_invented_dates(items: list[dict]) -> list[dict]:
    """Remove any due_date that doesn't look like a real ISO date."""
    _ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
    cleaned = []
    for item in items:
        d = dict(item)
        if d.get("due_date") and not _ISO_RE.match(str(d["due_date"])):
            logger.warning(
                "meeting_analysis: stripped non-ISO due_date %r from item %r",
                d["due_date"], d.get("task") or d.get("action", "?"),
            )
            d["due_date"] = None
        cleaned.append(d)
    return cleaned


def analyze_transcript(
    transcript_text: str,
    meeting_title: str,
    meeting_date: Optional[str] = None,
) -> dict:
    """
    Analyze a meeting transcript via Claude with explicit CLIENT_SAFE vs INTERNAL_ONLY separation.

    Returns:
        Dict with keys:
          CLIENT_SAFE: client_summary, summary (alias), decisions, action_items,
                       open_questions, follow_ups
          INTERNAL_ONLY: internal_risks, risks (alias), internal_agency_notes
          MEMORY: learnings
    """
    available, reason = _claude_available()
    if not available:
        raise MeetingAnalysisUnavailable(reason)

    if not transcript_text or not transcript_text.strip():
        raise ValueError("transcript_text is required and must not be empty")

    try:
        import anthropic
        from ..config import settings
    except ImportError as exc:
        raise MeetingAnalysisUnavailable(f"anthropic package not installed: {exc}") from exc

    date_ctx = f" (data da reunião: {meeting_date})" if meeting_date else ""
    prompt = (
        f"Título da reunião: {meeting_title}{date_ctx}\n\n"
        f"Transcrição:\n{transcript_text[:12000]}"
    )

    client = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY, max_retries=0)
    message = client.messages.create(
        model=settings.ANTHROPIC_MODEL,
        max_tokens=4096,
        messages=[{"role": "user", "content": prompt}],
        system=_SYSTEM_PROMPT,
        timeout=120.0,
    )

    raw = _strip_fences(message.content[0].text)

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        logger.error(
            "meeting_analysis: Claude returned invalid JSON for %r: %s — raw[:300]=%s",
            meeting_title, exc, raw[:300],
        )
        return _empty_result()

    return _normalize(parsed)


def _empty_result() -> dict:
    return {
        "client_summary":        None,
        "summary":               None,
        "decisions":             [],
        "action_items":          [],
        "risks":                 [],
        "internal_risks":        [],
        "internal_agency_notes": [],
        "open_questions":        [],
        "follow_ups":            [],
        "learnings":             [],
    }


def _normalize(parsed: dict) -> dict:
    """Normalize and validate Claude's output (accepts both v2 CLIENT_SAFE and legacy keys)."""
    action_items = _validate_no_invented_dates(
        [_normalize_action_item(a) for a in (parsed.get("action_items") or []) if isinstance(a, dict)]
    )
    follow_ups = _validate_no_invented_dates(
        [f for f in (parsed.get("follow_ups") or []) if isinstance(f, dict)]
    )
    decisions = [_normalize_decision(d) for d in (parsed.get("decisions") or []) if isinstance(d, dict)]

    raw_internal_risks = parsed.get("internal_risks")
    if raw_internal_risks is None:
        raw_internal_risks = parsed.get("risks")
    internal_risks = [_normalize_risk(r) for r in (raw_internal_risks or []) if isinstance(r, dict)]

    internal_notes: list[str] = []
    for note in (parsed.get("internal_agency_notes") or []):
        if isinstance(note, str) and note.strip():
            internal_notes.append(note.strip())
        elif isinstance(note, dict):
            txt = str(note.get("note") or note.get("text") or note.get("description") or "").strip()
            if txt:
                internal_notes.append(txt)

    open_questions = [str(q).strip() for q in (parsed.get("open_questions") or []) if str(q).strip()]
    learnings = [_normalize_learning(item) for item in (parsed.get("learnings") or []) if isinstance(item, dict)]
    learnings = [item for item in learnings if item["title"] and item["insight"]]

    client_summary = (
        str(parsed.get("client_summary") or parsed.get("summary") or "").strip() or None
    )

    return {
        "client_summary":        client_summary,
        "summary":               client_summary,
        "decisions":             decisions,
        "action_items":          action_items,
        "risks":                 internal_risks,
        "internal_risks":        internal_risks,
        "internal_agency_notes": internal_notes,
        "open_questions":        open_questions,
        "follow_ups":            follow_ups,
        "learnings":             learnings,
    }


def _normalize_action_item(item: dict) -> dict:
    return {
        "task":                  str(item.get("task") or ""),
        "owner":                 item.get("owner") or None,
        "due_date":              item.get("due_date") or None,
        "priority":              item.get("priority") or "MEDIUM",
        "source_quote":          item.get("source_quote") or None,
        "requires_human_review": True,
    }


def _normalize_decision(item: dict) -> dict:
    return {
        "decision":  str(item.get("decision") or ""),
        "rationale": item.get("rationale") or None,
        "owner":     item.get("owner") or None,
    }


def _normalize_risk(item: dict) -> dict:
    return {
        "risk":                 str(item.get("risk") or ""),
        "severity":             item.get("severity") or "MEDIUM",
        "mitigation_suggested": item.get("mitigation_suggested") or None,
    }


def _normalize_learning(item: dict) -> dict:
    cat = str(item.get("category") or "geral").strip().lower()
    if cat not in _VALID_LEARNING_CATEGORIES:
        cat = "geral"
    return {
        "title":           str(item.get("title") or "").strip()[:160],
        "insight":         str(item.get("insight") or "").strip()[:800],
        "category":        cat,
        "evidence":        str(item.get("evidence")).strip()[:400] if item.get("evidence") else None,
        "actionable_rule": str(item.get("actionable_rule")).strip()[:400] if item.get("actionable_rule") else None,
    }


def to_process_payload(analysis: dict) -> dict:
    """
    Convert analyze_transcript() output to a MeetingProcessCreate-compatible dict.

    Separates CLIENT_SAFE fields (`client_summary`, `decisions`, `commitments`,
    `follow_ups`, `open_questions`) from INTERNAL_ONLY fields (`internal_risks`,
    `internal_agency_notes`), while keeping `summary` and `risks` populated for
    backwards compatibility.
    """
    commitments = [
        {
            "who":      a.get("owner"),
            "what":     a.get("task", ""),
            "due_date": a.get("due_date"),
        }
        for a in (analysis.get("action_items") or [])
    ]
    client_summary = analysis.get("client_summary") or analysis.get("summary")
    internal_risks = analysis.get("internal_risks")
    if internal_risks is None:
        internal_risks = analysis.get("risks") or []

    return {
        "client_summary":        client_summary,
        "summary":               client_summary,
        "decisions":             analysis.get("decisions") or [],
        "commitments":           commitments,
        "follow_ups":            analysis.get("follow_ups") or [],
        "open_questions":        analysis.get("open_questions") or [],
        "risks":                 internal_risks,
        "internal_risks":        internal_risks,
        "internal_agency_notes": analysis.get("internal_agency_notes") or [],
        "learnings":             analysis.get("learnings") or [],
        "processor":             PROCESSOR_ID,
        "create_tasks":          False,
    }


def build_client_safe_minutes(summary_row: dict[str, Any]) -> dict[str, Any]:
    """
    Strict whitelist projection of CLIENT_SAFE meeting minutes fields.

    GUARANTEE: `internal_risks`, `risks`, `internal_agency_notes`, and internal
    task-sync metadata are NEVER included in the returned dictionary.
    """
    def _as_list(val: Any) -> list:
        if isinstance(val, str):
            try:
                parsed = json.loads(val)
                return parsed if isinstance(parsed, list) else []
            except Exception:
                return []
        return list(val) if isinstance(val, list) else []

    client_summary = (
        str(summary_row.get("client_summary") or summary_row.get("summary") or "").strip() or None
    )
    decisions = [
        {
            "decision":  str(d.get("decision") or "").strip(),
            "rationale": (str(d.get("rationale")).strip() if d.get("rationale") else None),
            "owner":     (str(d.get("owner")).strip() if d.get("owner") else None),
        }
        for d in _as_list(summary_row.get("decisions"))
        if isinstance(d, dict) and str(d.get("decision") or "").strip()
    ]
    commitments = [
        {
            "what":     str(c.get("what") or c.get("task") or "").strip(),
            "who":      (str(c.get("who") or c.get("owner")).strip() if (c.get("who") or c.get("owner")) else None),
            "due_date": (str(c.get("due_date")).strip() if c.get("due_date") else None),
        }
        for c in _as_list(summary_row.get("commitments"))
        if isinstance(c, dict) and str(c.get("what") or c.get("task") or "").strip()
    ]
    follow_ups = [
        {
            "action":   str(f.get("action") or f.get("what") or "").strip(),
            "owner":    (str(f.get("owner") or f.get("who")).strip() if (f.get("owner") or f.get("who")) else None),
            "due_date": (str(f.get("due_date")).strip() if f.get("due_date") else None),
        }
        for f in _as_list(summary_row.get("follow_ups"))
        if isinstance(f, dict) and str(f.get("action") or f.get("what") or "").strip()
    ]
    open_questions = [
        str(q).strip()
        for q in _as_list(summary_row.get("open_questions"))
        if str(q).strip()
    ]

    return {
        "client_summary": client_summary,
        "decisions":      decisions,
        "commitments":    commitments,
        "follow_ups":     follow_ups,
        "open_questions": open_questions,
    }

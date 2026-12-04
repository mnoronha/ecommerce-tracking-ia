"""
Structured Manual Optimization Ingestion — Delivery 2.

Parses free-text optimization notes (from API or Telegram) into canonical
`core_change_log` manual entries (`source='MANUAL'`, `confidence='CONFIRMED'`),
using Claude (fast model tier via `model_router.select_model("classification")`)
with a complete deterministic fallback so ingestion works reliably even when
the LLM is disabled, rate-limited, or unavailable.

Invariants:
- Never fabricates metrics or mutates ad platforms.
- Never guesses an unknown client — raises `ClientResolutionError` when no
  active client matches.
- Idempotent persistence via deterministic `external_change_id` fingerprint
  (supports explicit `idempotency_key` such as Telegram `chat_id:message_id`
  or content+minute hashing).
"""
from __future__ import annotations

import hashlib
import html
import json
import logging
import os
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional

from ..agency_api.v1.enums import ChangeType
from ..config import settings
from .model_router import select_model

logger = logging.getLogger(__name__)

# ── Canonical constants ───────────────────────────────────────────────────────

ALLOWED_CHANNELS: tuple[str, ...] = ("meta", "google", "site", "cro", "geral")

CHANNEL_DISPLAY_LABELS: dict[str, str] = {
    "meta":   "Meta Ads",
    "google": "Google Ads",
    "site":   "Site",
    "cro":    "CRO",
    "geral":  "Geral",
}

_VALID_CHANGE_TYPES: frozenset[str] = frozenset(ct.value for ct in ChangeType)

# Known client aliases (normalized lowercase, accent-stripped) → canonical slug.
# Always cross-referenced against active DB clients when available.
CLIENT_ALIASES: dict[str, tuple[str, ...]] = {
    "dipua": (
        "dipua",
        "dipua-qe5p",
    ),
    "lk-sneakers": (
        "lk sneakers",
        "lk-sneakers",
        "lksneakers",
        "lk",
    ),
    "enutri": (
        "e-nutri",
        "e nutri",
        "enutri",
        "enutri-4sph",
    ),
    "clinica-tarcio-caetano": (
        "clinica dr tarcio caetano",
        "clinica dr tarcio",
        "clinica tarcio caetano",
        "clinica tarcio",
        "dr tarcio caetano",
        "dr tarcio",
        "tarcio caetano",
        "tarcio",
        "clinica-tarcio-caetano",
        "clinica-dr-tarcio-m970",
    ),
    "zipper-galeria": (
        "zipper galeria",
        "galeria zipper",
        "zipper-galeria",
        "zipper-galeria-bvlu",
        "zipper",
    ),
    "spiti-auction": (
        "spiti auction",
        "spiti-auction",
        "spiti-auction-d0yf",
        "spiti",
    ),
}

_CHANNEL_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("meta", (
        "meta ads", "meta", "facebook ads", "facebook", "fb ads", "fb",
        "instagram", "insta", "ig", "reels", "stories", "advantage+",
        "catalogo meta",
    )),
    ("google", (
        "google ads", "google", "gads", "pmax", "performance max",
        "google shopping", "shopping", "search", "pesquisa", "youtube",
        "merchant center", "gmc", "palavra-chave", "palavras-chave",
        "keyword", "keywords", "negativacao", "negativamos",
    )),
    ("cro", (
        "site & cro", "site/cro", "cro", "taxa de conversao", "teste ab",
        "teste a/b", "a/b test", "ab test", "checkout", "carrinho",
        "heatmap", "clareza", "clarity", "hotjar", "ux", "funil",
    )),
    ("site", (
        "site", "loja", "shopify", "vnda", "landing page", "pagina de produto",
        "pagina", "banner", "vitrine", "home", "popup", "pop-up",
        "cupom", "frete", "tracking", "pixel", "gtm", "ga4", "tag manager",
    )),
    ("geral", (
        "geral", "estrategia", "comercial", "oferta", "operacao", "outro",
    )),
)

# Ordered by priority/specificity for deterministic ChangeType classification
_CHANGE_TYPE_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("BUDGET", (
        "orcamento", "budget", "verba", "investimento", "diario",
        "subimos verba", "aumentamos verba", "reduzimos verba",
        "escalamos", "escalar", "corte de verba", "cbo", "abo",
    )),
    ("TARGET_ROAS", (
        "troas", "target roas", "roas alvo", "meta de roas",
    )),
    ("TARGET_CPA", (
        "tcpa", "target cpa", "cpa alvo", "meta de cpa",
    )),
    ("BID_STRATEGY", (
        "estrategia de lance", "lance", "bid", "maximizar conversoes",
        "custo por resultado", "bid cap", "cost cap",
    )),
    ("CAMPAIGN_PAUSE", (
        "pausamos campanha", "pausada campanha", "pausa de campanha",
        "desativamos campanha", "desligamos campanha",
    )),
    ("CAMPAIGN_LAUNCH", (
        "nova campanha", "subimos campanha", "criamos campanha",
        "ativamos campanha", "lancamos campanha", "ligamos campanha",
    )),
    ("CREATIVE_PAUSE", (
        "pausamos criativo", "pausamos o criativo", "pausado criativo",
        "pausa de criativo", "pausamos anuncio", "desativamos criativo",
        "desativamos anuncio", "fadiga",
    )),
    ("CREATIVE_REPLACED", (
        "substituimos criativo", "trocamos criativo", "troca de criativo",
        "renovacao de criativo", "atualizamos criativo",
    )),
    ("CREATIVE_LAUNCH", (
        "novo criativo", "novos criativos", "subimos criativo",
        "subimos novos criativos", "lancamos criativo", "criativo novo",
        "novos anuncios", "adicionamos criativo", "ugc", "video novo",
    )),
    ("NEGATIVE_KEYWORD_ADDED", (
        "negativamos", "negativacao", "palavra negativa", "palavras negativas",
        "termo negativo", "termos negativos",
    )),
    ("KEYWORD_ADDED", (
        "novas palavras-chave", "adicionamos palavra-chave", "adicionamos keyword",
        "incluimos termo",
    )),
    ("KEYWORD_REMOVED", (
        "removemos palavra-chave", "pausamos palavra-chave", "removemos keyword",
    )),
    ("AUDIENCE", (
        "publico", "audiencia", "lookalike", "remarketing", "segmentacao",
        "interesse", "lista de clientes", "exclusao de publico",
    )),
    ("OFFER", (
        "oferta", "cupom", "desconto", "promocao", "frete gratis",
        "combo", "kit", "black friday", "sale", "preco",
    )),
    ("LANDING_PAGE", (
        "landing page", "checkout", "carrinho", "pagina", "banner",
        "vitrine", "home", "layout", "ux", "cro", "teste ab", "teste a/b",
        "velocidade", "cta", "popup", "pop-up",
    )),
    ("TRACKING", (
        "pixel", "tracking", "capi", "ga4", "gtm", "tag", "conversao",
        "evento", "utm", "webhook",
    )),
    ("SHOPPING_PRODUCT_SCOPE_CHANGE", (
        "feed", "merchant center", "gmc", "sku", "produtos no shopping",
        "catalogo de produtos",
    )),
)

_COMMAND_PREFIX_RE = re.compile(
    r"^\s*/otimiza(?:cao|ção)(?:@[A-Za-z0-9_]+)?\b[:\-\s]*",
    re.IGNORECASE,
)

_CAUSAL_SPLIT_RE = re.compile(
    r"\b(?:motivo|hip[oó]tese|razao|raz[aã]o)\s*:\s*(.+)$"
    r"|\b(?:porque|devido\s+[aà]s?|devido\s+aos?|em\s+raz[aã]o\s+de|pois)\s+(.+)$"
    r"|\bpor\s+(fadiga[^,;.]*|baixa\s+convers[aã]o[^,;.]*|cpa\s+alto[^,;.]*|roas[^,;.]*|satura[cç][aã]o[^,;.]*|performance[^,;.]*|queda[^,;.]*|melhorar[^,;.]*|reduzir[^,;.]*|aumentar[^,;.]*|falta[^,;.]*)$",
    re.IGNORECASE,
)

_BEFORE_AFTER_RE = re.compile(
    r"\bde\s+([R$\d.,%]+(?:\s*/\s*dia)?)\s+para\s+([R$\d.,%]+(?:\s*/\s*dia)?)",
    re.IGNORECASE,
)

_ENTITY_HINT_RE = re.compile(
    r"\b(?:campanha|conjunto|adset|criativo|an[uú]ncio|cat[aá]logo|pmax|shopping|search|p[aá]gina|checkout|banner|oferta|cupom)\s+([A-Za-zÀ-ÿ0-9_\-/+ ]{2,45})",
    re.IGNORECASE,
)


# ── Exceptions & Data Models ──────────────────────────────────────────────────

class ClientResolutionError(ValueError):
    """Raised when no active client can be identified from the free-text note."""


class EmptyOptimizationTextError(ValueError):
    """Raised when the optimization text has no actionable content."""


@dataclass(frozen=True)
class ParsedOptimization:
    client_id: Optional[str]
    client_name: Optional[str]
    channel: str
    change_type: str
    entity_type: str
    entity_name: str
    description: str
    reason: Optional[str]
    reported_by: str
    occurred_at: datetime
    before: Optional[str] = None
    after: Optional[str] = None
    parser_mode: str = "deterministic"  # "claude" | "deterministic"
    raw_text: str = ""


@dataclass(frozen=True)
class IngestedOptimization:
    id: str
    client_id: str
    client_name: str
    channel: str
    channel_label: str
    change_type: str
    entity_type: str
    entity_name: str
    description: str
    reason: Optional[str]
    reported_by: str
    occurred_at: datetime
    source: str
    parser_mode: str
    deduplicated: bool
    summary_text: str


# ── Normalization helpers ─────────────────────────────────────────────────────

def normalize_text(text: str) -> str:
    """Lowercase, strip diacritics, and collapse whitespace."""
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFKD", str(text))
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", ascii_only.lower()).strip()


def strip_command_prefix(text: str) -> str:
    """Remove leading `/otimizacao` or `/otimizacao@BotName` command token."""
    return _COMMAND_PREFIX_RE.sub("", text or "", count=1).strip()


def normalize_channel(raw: Optional[str]) -> str:
    """Map arbitrary channel aliases to one of ALLOWED_CHANNELS."""
    norm = normalize_text(raw or "")
    if not norm:
        return "geral"
    if norm in ALLOWED_CHANNELS:
        return norm
    for canonical, keywords in _CHANNEL_KEYWORDS:
        for kw in keywords:
            if norm == kw or _word_match(norm, kw):
                return canonical
    return "geral"


def normalize_change_type(raw: Optional[str]) -> str:
    """Validate and normalize a ChangeType string, defaulting to OTHER."""
    val = (raw or "").strip().upper()
    if val in _VALID_CHANGE_TYPES:
        return val
    return ChangeType.OTHER.value


def _word_match(haystack_norm: str, needle_norm: str) -> bool:
    if not haystack_norm or not needle_norm:
        return False
    pattern = r"(?<![a-z0-9])" + re.escape(needle_norm) + r"(?![a-z0-9])"
    return re.search(pattern, haystack_norm) is not None


def _clean_sentence(text: str) -> str:
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    cleaned = cleaned.strip("|-:• ")
    if cleaned and cleaned[0].islower():
        cleaned = cleaned[0].upper() + cleaned[1:]
    return cleaned


def _infer_entity_type(channel: str, change_type: str, body_norm: str) -> str:
    if change_type in ("CREATIVE_LAUNCH", "CREATIVE_PAUSE", "CREATIVE_ADDED", "CREATIVE_REPLACED"):
        return "CREATIVE"
    if change_type == "AUDIENCE":
        return "AUDIENCE"
    if change_type == "LANDING_PAGE" or channel in ("site", "cro"):
        return "LANDING_PAGE"
    if change_type == "OFFER":
        return "OFFER"
    if change_type == "TRACKING":
        return "TRACKING"
    if change_type in ("BUDGET", "TARGET_ROAS", "TARGET_CPA", "BID_STRATEGY", "CAMPAIGN_LAUNCH", "CAMPAIGN_PAUSE"):
        return "CAMPAIGN"
    if "criativo" in body_norm or "anuncio" in body_norm:
        return "CREATIVE"
    if "campanha" in body_norm or "catalogo" in body_norm or "pmax" in body_norm:
        return "CAMPAIGN"
    return "OTHER"


# ── Client Loading & Resolution ───────────────────────────────────────────────

def load_active_clients(db) -> list[dict[str, Any]]:
    """Load active canonical clients from Supabase `clients` table."""
    try:
        res = (
            db.table("clients")
            .select("id, client_id, pixel_id, name, is_active")
            .not_.is_("client_id", "null")
            .eq("is_active", True)
            .execute()
        )
        return [
            r for r in (res.data or [])
            if isinstance(r, dict) and r.get("client_id")
        ]
    except Exception as exc:
        logger.warning("manual_optimizations: failed to load active clients: %s", exc)
        return []


def _build_client_alias_table(clients: list[dict[str, Any]]) -> list[tuple[str, str, str]]:
    """
    Build sorted list of (normalized_alias, canonical_slug, display_name)
    longest-alias-first to avoid ambiguous substring collisions.
    """
    entries: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str]] = set()

    def _add(alias: str, slug: str, name: str) -> None:
        norm_alias = normalize_text(alias)
        if not norm_alias or len(norm_alias) < 2:
            return
        key = (norm_alias, slug)
        if key not in seen:
            seen.add(key)
            entries.append((norm_alias, slug, name))

    slug_to_name: dict[str, str] = {}
    for row in clients:
        slug = str(row.get("client_id") or "").strip()
        if not slug:
            continue
        name = str(row.get("name") or slug).strip()
        slug_to_name[slug] = name
        _add(slug, slug, name)
        _add(name, slug, name)
        if row.get("pixel_id"):
            _add(str(row["pixel_id"]), slug, name)
        # Also add simplified name without punctuation/hyphens
        simplified = re.sub(r"[-_]+", " ", slug)
        _add(simplified, slug, name)
        # First word of multi-word name if distinctive (>= 4 chars and not generic)
        generic_words = {"clinica", "loja", "store", "marca", "grupo", "galeria", "dr", "dra"}
        for tok in normalize_text(name).split():
            if len(tok) >= 4 and tok not in generic_words:
                _add(tok, slug, name)

    # Register curated aliases for every matching active client
    for slug, aliases in CLIENT_ALIASES.items():
        if slug in slug_to_name:
            display = slug_to_name[slug]
            for alias in aliases:
                _add(alias, slug, display)
        elif not clients:
            # Offline/test fallback when no DB clients list is supplied
            display = slug.replace("-", " ").title()
            for alias in aliases:
                _add(alias, slug, display)

    # Longest aliases first so "lk sneakers" beats "lk" and "clinica dr tarcio" beats "tarcio"
    entries.sort(key=lambda item: len(item[0]), reverse=True)
    return entries


def resolve_client_from_text(
    text: str,
    clients: list[dict[str, Any]],
    *,
    client_hint: Optional[str] = None,
) -> tuple[Optional[str], Optional[str]]:
    """
    Identify (canonical_client_slug, display_name) from a hint or free-text message.
    Returns (None, None) if no active client matches — never guesses.
    """
    alias_table = _build_client_alias_table(clients)
    if not alias_table:
        return None, None

    def _match_segment(seg: str, *, exact_first: bool = True) -> tuple[Optional[str], Optional[str]]:
        norm_seg = normalize_text(seg)
        if not norm_seg:
            return None, None
        if exact_first:
            for alias, slug, name in alias_table:
                if norm_seg == alias:
                    return slug, name
        for alias, slug, name in alias_table:
            if _word_match(norm_seg, alias):
                return slug, name
        return None, None

    # 1. Explicit hint takes top priority
    if client_hint and client_hint.strip():
        slug, name = _match_segment(client_hint, exact_first=True)
        if slug:
            return slug, name

    cleaned = strip_command_prefix(text)
    if not cleaned:
        return None, None

    # 2. Structured prefix before `|` (e.g. "Dipua | Meta: ...")
    if "|" in cleaned:
        first_part = cleaned.split("|", 1)[0].strip()
        slug, name = _match_segment(first_part, exact_first=True)
        if slug:
            return slug, name

    # 3. Short prefix before `:` or ` - ` (e.g. "Dipua: subimos orçamento" or "LK - Meta: ...")
    prefix_match = re.match(r"^([^:\-\n]{2,40})(?:\s*[:\-]\s+)", cleaned)
    if prefix_match:
        slug, name = _match_segment(prefix_match.group(1), exact_first=True)
        if slug:
            return slug, name

    # 4. Scan full text (longest alias first with word boundaries)
    return _match_segment(cleaned, exact_first=False)


# ── Deterministic Parser ──────────────────────────────────────────────────────

def _split_structured_message(
    raw_text: str,
    client_slug: Optional[str],
    clients: list[dict[str, Any]],
) -> tuple[Optional[str], str]:
    """
    Split patterns like:
      - "Dipua | Meta: subimos orçamento de Catálogo +20%..."
      - "LK | Google Ads | negativamos termos..."
      - "Enutri - Site: ajustamos banner..."
      - "Tárcio: pausamos criativo 03"
    Returns (explicit_channel_hint, cleaned_body).
    """
    cleaned = strip_command_prefix(raw_text)
    explicit_channel: Optional[str] = None
    body = cleaned

    # Case 1: pipe-separated ("Client | Meta: action" or "Client | Meta | action")
    if "|" in cleaned:
        parts = [p.strip() for p in cleaned.split("|") if p.strip()]
        if len(parts) >= 2:
            # First part is usually client; inspect rest
            rest = " | ".join(parts[1:])
            if len(parts) >= 3:
                cand_ch = _detect_explicit_channel_token(parts[1])
                if cand_ch:
                    explicit_channel = cand_ch
                    rest = " | ".join(parts[2:])
            else:
                # Check "Meta: action" or "Meta - action" inside parts[1]
                m = re.match(r"^([^:\-\n]{2,25})\s*[:\-]\s*(.+)$", parts[1], re.DOTALL)
                if m:
                    cand_ch = _detect_explicit_channel_token(m.group(1))
                    if cand_ch:
                        explicit_channel = cand_ch
                        rest = m.group(2).strip()
            body = rest
    else:
        # Case 2: "Client: Meta - action" or "Client - Meta: action" or "Client: action"
        m = re.match(r"^([^:\-\n]{2,40})\s*[:\-]\s*(.+)$", cleaned, re.DOTALL)
        if m and client_slug:
            left_norm = normalize_text(m.group(1))
            # Check if left side is the client (or client + channel)
            alias_table = _build_client_alias_table(clients)
            client_aliases = [a for a, s, _ in alias_table if s == client_slug]
            if any(left_norm == a or _word_match(left_norm, a) for a in client_aliases):
                # Maybe left side also mentions channel ("Dipua Meta: ...")
                cand_ch = _detect_explicit_channel_token(left_norm)
                if cand_ch:
                    explicit_channel = cand_ch
                body = m.group(2).strip()
                # Check if body starts with "Meta: ..." or "Google Ads - ..."
                m2 = re.match(r"^([^:\-\n]{2,25})\s*[:\-]\s*(.+)$", body, re.DOTALL)
                if m2:
                    cand_ch2 = _detect_explicit_channel_token(m2.group(1))
                    if cand_ch2:
                        explicit_channel = cand_ch2
                        body = m2.group(2).strip()

    return explicit_channel, body.strip()


def _detect_explicit_channel_token(segment: str) -> Optional[str]:
    norm = normalize_text(segment)
    if not norm:
        return None
    for canonical, keywords in _CHANNEL_KEYWORDS:
        for kw in keywords:
            if norm == kw or _word_match(norm, kw):
                return canonical
    return None


def _detect_channel(explicit_hint: Optional[str], body: str) -> str:
    if explicit_hint and explicit_hint in ALLOWED_CHANNELS:
        return explicit_hint
    body_norm = normalize_text(body)
    for canonical, keywords in _CHANNEL_KEYWORDS:
        if canonical == "geral":
            continue
        for kw in keywords:
            if _word_match(body_norm, kw):
                return canonical
    return "geral"


def _detect_change_type(body: str, channel: str) -> str:
    body_norm = normalize_text(body)
    for change_type, keywords in _CHANGE_TYPE_RULES:
        for kw in keywords:
            if _word_match(body_norm, kw):
                return change_type
    # Percentage budget tweak heuristic (e.g. "+20%", "-15%" in paid media)
    if channel in ("meta", "google") and re.search(r"[+\-]\s*\d+\s*%", body_norm):
        return ChangeType.BUDGET.value
    if channel in ("site", "cro"):
        return ChangeType.LANDING_PAGE.value
    return ChangeType.OTHER.value


def _extract_reason(body: str) -> Optional[str]:
    m = _CAUSAL_SPLIT_RE.search(body)
    if not m:
        return None
    raw_reason = next((g for g in m.groups() if g), None)
    if not raw_reason:
        return None
    cleaned = _clean_sentence(raw_reason.rstrip("."))
    return cleaned[:240] if cleaned else None


def _extract_entity_name(body: str, channel: str, change_type: str) -> str:
    m = _ENTITY_HINT_RE.search(body)
    if m:
        snippet = re.split(r"\s+(?:por|porque|devido|para|e\s+pausamos|e\s+subimos|em\s+\+?-?\d)", m.group(0), maxsplit=1, flags=re.IGNORECASE)[0]
        snippet = snippet.strip(" ,.;:-")
        if 3 <= len(snippet) <= 90:
            return _clean_sentence(snippet)
    # Compact fallback: first clause of description up to 80 chars
    first_clause = re.split(r"[.;\n]", body, maxsplit=1)[0].strip()
    if first_clause:
        trimmed = first_clause[:80].rstrip(" ,;:-")
        return _clean_sentence(trimmed)
    return f"{CHANNEL_DISPLAY_LABELS.get(channel, 'Geral')} — {change_type}"


def parse_optimization_deterministic(
    text: str,
    clients: list[dict[str, Any]],
    *,
    client_hint: Optional[str] = None,
    reported_by: Optional[str] = None,
    occurred_at: Optional[datetime] = None,
) -> ParsedOptimization:
    """Pure deterministic parser (zero external network/LLM calls)."""
    cleaned_raw = strip_command_prefix(text)
    if not cleaned_raw:
        raise EmptyOptimizationTextError("Texto da otimização está vazio.")

    client_slug, client_name = resolve_client_from_text(
        cleaned_raw,
        clients,
        client_hint=client_hint,
    )
    explicit_channel, body = _split_structured_message(cleaned_raw, client_slug, clients)
    if not body:
        raise EmptyOptimizationTextError("Descreva a otimização realizada.")

    channel = _detect_channel(explicit_channel, body)
    change_type = _detect_change_type(body, channel)
    reason = _extract_reason(body)
    description = _clean_sentence(body)
    entity_name = _extract_entity_name(body, channel, change_type)
    entity_type = _infer_entity_type(channel, change_type, normalize_text(body))

    before_val: Optional[str] = None
    after_val: Optional[str] = None
    ba = _BEFORE_AFTER_RE.search(body)
    if ba:
        before_val = ba.group(1).strip()
        after_val = ba.group(2).strip()

    ts = occurred_at or datetime.now(timezone.utc)
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)

    return ParsedOptimization(
        client_id=client_slug,
        client_name=client_name,
        channel=channel,
        change_type=change_type,
        entity_type=entity_type,
        entity_name=entity_name,
        description=description,
        reason=reason,
        reported_by=(reported_by or "agency_admin").strip() or "agency_admin",
        occurred_at=ts,
        before=before_val,
        after=after_val,
        parser_mode="deterministic",
        raw_text=text,
    )


# ── Claude Structured Parser (with automatic deterministic fallback) ──────────

def _claude_parser_enabled() -> bool:
    api_key = (getattr(settings, "ANTHROPIC_API_KEY", "") or os.getenv("ANTHROPIC_API_KEY", "")).strip()
    if not api_key:
        return False
    credits_flag = os.getenv("ANTHROPIC_CREDITS_OK", "").strip().lower()
    if credits_flag in ("0", "false", "no", "off"):
        return False
    return True


def _strip_json_fences(raw: str) -> str:
    txt = (raw or "").strip()
    if txt.startswith("```json"):
        txt = txt[7:]
    elif txt.startswith("```"):
        txt = txt[3:]
    if txt.endswith("```"):
        txt = txt[:-3]
    return txt.strip()


def _parse_optimization_with_claude(
    text: str,
    clients: list[dict[str, Any]],
    *,
    client_hint: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    """
    Call Claude (fast classification model tier) to extract structured fields
    from a natural-language optimization note. Returns None on any failure.
    """
    if not _claude_parser_enabled():
        return None

    try:
        import anthropic
    except ImportError:
        logger.debug("manual_optimizations: anthropic SDK not installed, using deterministic fallback")
        return None

    clients_catalog = [
        {
            "client_id": c.get("client_id"),
            "name": c.get("name"),
            "aliases": list(CLIENT_ALIASES.get(str(c.get("client_id") or ""), ())),
        }
        for c in clients
        if c.get("client_id")
    ]

    system_prompt = (
        "Você extrai otimizações manuais de marketing/e-commerce para registro canônico.\n"
        "Responda APENAS com um objeto JSON válido (sem markdown, sem comentários).\n"
        "Campos obrigatórios do JSON:\n"
        "- client_id: slug exato da lista de clientes ativos (ou null se não identificável)\n"
        "- channel: exatamente um de [\"meta\", \"google\", \"site\", \"cro\", \"geral\"]\n"
        "- change_type: exatamente um de "
        + json.dumps(sorted(_VALID_CHANGE_TYPES))
        + "\n"
        "- entity_type: um de [\"CAMPAIGN\", \"ADSET\", \"CREATIVE\", \"AUDIENCE\", \"LANDING_PAGE\", \"OFFER\", \"TRACKING\", \"OTHER\"]\n"
        "- entity_name: nome curto da entidade/campanha/criativo/elemento alterado (máx 90 chars)\n"
        "- description: resumo claro e objetivo em português do que foi feito (máx 400 chars)\n"
        "- reason: motivo ou hipótese se informado no texto, senão null\n"
        "- before: valor/estado anterior se explicitamente citado, senão null\n"
        "- after: valor/estado novo se explicitamente citado, senão null\n"
        "REGRAS: Nunca invente dados ou clientes. Se não houver cliente correspondente na lista, retorne client_id=null."
    )

    user_payload = {
        "message": strip_command_prefix(text),
        "client_hint": client_hint,
        "active_clients": clients_catalog,
    }

    try:
        api_key = (getattr(settings, "ANTHROPIC_API_KEY", "") or os.getenv("ANTHROPIC_API_KEY", "")).strip()
        model_id = select_model("classification")
        client = anthropic.Anthropic(api_key=api_key, max_retries=0, timeout=8.0)
        msg = client.messages.create(
            model=model_id,
            max_tokens=450,
            temperature=0,
            system=system_prompt,
            messages=[{"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)}],
        )
        content_blocks = getattr(msg, "content", None) or []
        raw_out = "".join(
            getattr(b, "text", "") for b in content_blocks if getattr(b, "type", "") == "text"
        )
        parsed = json.loads(_strip_json_fences(raw_out))
        return parsed if isinstance(parsed, dict) else None
    except Exception as exc:
        logger.warning("manual_optimizations: Claude parser failed (%s) — falling back to deterministic", exc)
        return None


def parse_optimization_text(
    text: str,
    clients: list[dict[str, Any]],
    *,
    client_hint: Optional[str] = None,
    reported_by: Optional[str] = None,
    occurred_at: Optional[datetime] = None,
    use_llm: bool = True,
) -> ParsedOptimization:
    """
    Parse free-text optimization note using Claude when available, validated
    against canonical constraints and merged with the deterministic parser.
    """
    det = parse_optimization_deterministic(
        text,
        clients,
        client_hint=client_hint,
        reported_by=reported_by,
        occurred_at=occurred_at,
    )

    if not use_llm:
        return det

    llm_raw = _parse_optimization_with_claude(text, clients, client_hint=client_hint)
    if not llm_raw:
        return det

    valid_slugs = {str(c["client_id"]): str(c.get("name") or c["client_id"]) for c in clients if c.get("client_id")}

    # Validate client_id strictly against active DB clients (if list provided)
    llm_slug = str(llm_raw.get("client_id") or "").strip() or None
    if llm_slug and valid_slugs and llm_slug in valid_slugs:
        resolved_slug = llm_slug
        resolved_name = valid_slugs[llm_slug]
    elif llm_slug and not valid_slugs:
        resolved_slug = llm_slug
        resolved_name = det.client_name or llm_slug
    else:
        resolved_slug = det.client_id
        resolved_name = det.client_name

    llm_channel = normalize_channel(llm_raw.get("channel")) if llm_raw.get("channel") else det.channel
    llm_ct_raw = str(llm_raw.get("change_type") or "").strip().upper()
    llm_ct = llm_ct_raw if llm_ct_raw in _VALID_CHANGE_TYPES else det.change_type

    llm_entity_type = str(llm_raw.get("entity_type") or "").strip().upper()
    allowed_entity_types = {"CAMPAIGN", "ADSET", "CREATIVE", "AUDIENCE", "LANDING_PAGE", "OFFER", "TRACKING", "OTHER"}
    entity_type = llm_entity_type if llm_entity_type in allowed_entity_types else det.entity_type

    entity_name = _clean_sentence(str(llm_raw.get("entity_name") or ""))[:120] or det.entity_name
    description = _clean_sentence(str(llm_raw.get("description") or ""))[:500] or det.description
    reason_raw = llm_raw.get("reason")
    reason = _clean_sentence(str(reason_raw))[:300] if isinstance(reason_raw, str) and reason_raw.strip() else det.reason

    before_raw = llm_raw.get("before")
    before_val = str(before_raw).strip()[:120] if isinstance(before_raw, str) and before_raw.strip() else det.before
    after_raw = llm_raw.get("after")
    after_val = str(after_raw).strip()[:120] if isinstance(after_raw, str) and after_raw.strip() else det.after

    return ParsedOptimization(
        client_id=resolved_slug,
        client_name=resolved_name,
        channel=llm_channel,
        change_type=llm_ct,
        entity_type=entity_type,
        entity_name=entity_name,
        description=description,
        reason=reason,
        reported_by=det.reported_by,
        occurred_at=det.occurred_at,
        before=before_val,
        after=after_val,
        parser_mode="claude",
        raw_text=text,
    )


# ── Idempotent Persistence (`core_change_log`) ────────────────────────────────

def compute_optimization_fingerprint(
    parsed: ParsedOptimization,
    *,
    idempotency_key: Optional[str] = None,
) -> str:
    """
    Build deterministic SHA-256 `external_change_id` for idempotent deduplication.
    - When `idempotency_key` is provided (e.g. HTTP Idempotency-Key or Telegram
      `telegram:<chat_id>:<message_id>`), scopes deduplication to that key.
    - Otherwise hashes canonical fields at minute granularity.
    """
    slug = parsed.client_id or ""
    if idempotency_key and idempotency_key.strip():
        raw = f"opt-ingest:{slug}:{idempotency_key.strip()}"
    else:
        raw = ":".join([
            slug,
            parsed.channel.lower(),
            parsed.change_type,
            parsed.occurred_at.astimezone(timezone.utc).isoformat()[:16],
            normalize_text(parsed.description),
        ])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _format_summary_line(
    client_name: str,
    channel: str,
    description: str,
    record_id: str,
    *,
    deduplicated: bool = False,
) -> str:
    ch_label = CHANNEL_DISPLAY_LABELS.get(channel, channel.upper() or "Geral")
    short_desc = description if len(description) <= 180 else description[:177].rstrip() + "…"
    short_id = record_id[:8] if record_id else ""
    prefix = "Otimização já registrada" if deduplicated else "Otimização registrada"
    return f"{prefix} — {client_name} ({ch_label}): {short_desc}" + (f" [ID: {short_id}]" if short_id else "")


def format_telegram_confirmation(result: IngestedOptimization) -> str:
    """Short HTML-safe confirmation reply for Telegram threads."""
    icon = "ℹ️" if result.deduplicated else "✅"
    header = "Otimização já registrada" if result.deduplicated else "Otimização registrada"
    client_esc = html.escape(result.client_name)
    ch_esc = html.escape(result.channel_label)
    desc_trimmed = result.description if len(result.description) <= 200 else result.description[:197].rstrip() + "…"
    desc_esc = html.escape(desc_trimmed)
    short_id = html.escape(result.id[:8])
    return f"{icon} <b>{header}</b> — {client_esc} ({ch_esc}): {desc_esc} <code>#{short_id}</code>"


def _row_to_ingested(
    row: dict[str, Any],
    *,
    client_name: str,
    parser_mode: str,
    deduplicated: bool,
) -> IngestedOptimization:
    rec_id = str(row.get("id") or "")
    slug = str(row.get("client_id") or "")
    channel = str(row.get("channel") or "geral").lower()
    ch_label = CHANNEL_DISPLAY_LABELS.get(channel, channel.upper())
    desc = str(row.get("description") or row.get("entity_name_at_time") or "")
    occ_raw = row.get("occurred_at")
    if isinstance(occ_raw, datetime):
        occ = occ_raw
    else:
        try:
            occ = datetime.fromisoformat(str(occ_raw).replace("Z", "+00:00"))
        except Exception:
            occ = datetime.now(timezone.utc)

    return IngestedOptimization(
        id=rec_id,
        client_id=slug,
        client_name=client_name,
        channel=channel,
        channel_label=ch_label,
        change_type=str(row.get("change_type") or ChangeType.OTHER.value),
        entity_type=str(row.get("entity_type") or "OTHER"),
        entity_name=str(row.get("entity_name_at_time") or ""),
        description=desc,
        reason=row.get("reason"),
        reported_by=str(row.get("reported_by") or "agency_admin"),
        occurred_at=occ,
        source=str(row.get("source") or "MANUAL"),
        parser_mode=parser_mode,
        deduplicated=deduplicated,
        summary_text=_format_summary_line(
            client_name, channel, desc, rec_id, deduplicated=deduplicated
        ),
    )


def persist_manual_optimization(
    db,
    parsed: ParsedOptimization,
    *,
    idempotency_key: Optional[str] = None,
) -> IngestedOptimization:
    """
    Persist a ParsedOptimization into `core_change_log` idempotently.
    Returns existing row with `deduplicated=True` on replay/duplicate.
    """
    if not parsed.client_id:
        raise ClientResolutionError("Não foi possível identificar o cliente na mensagem.")

    slug = parsed.client_id
    display_name = parsed.client_name or slug
    fingerprint = compute_optimization_fingerprint(parsed, idempotency_key=idempotency_key)

    # 1. Pre-check existing fingerprint (idempotent replay)
    try:
        existing = (
            db.table("core_change_log")
            .select("*")
            .eq("client_id", slug)
            .eq("external_change_id", fingerprint)
            .maybe_single()
            .execute()
        )
        existing_row = existing.data if existing else None
        if isinstance(existing_row, list):
            existing_row = existing_row[0] if existing_row else None
        if existing_row:
            return _row_to_ingested(
                existing_row,
                client_name=display_name,
                parser_mode=parsed.parser_mode,
                deduplicated=True,
            )
    except Exception as exc:
        logger.warning("manual_optimizations: dedup lookup failed for %s: %s", slug, exc)

    # 2. Insert canonical MANUAL row into core_change_log
    payload: dict[str, Any] = {
        "client_id":           slug,
        "occurred_at":         parsed.occurred_at.astimezone(timezone.utc).isoformat(),
        "channel":             parsed.channel.lower(),
        "platform_account_id": "manual",
        "entity_type":         (parsed.entity_type or "OTHER").upper(),
        "entity_name_at_time": parsed.entity_name,
        "change_type":         normalize_change_type(parsed.change_type),
        "before_state":        {"value": parsed.before} if parsed.before else None,
        "after_state":         {"value": parsed.after} if parsed.after else None,
        "reason":              parsed.reason,
        "description":         parsed.description,
        "reported_by":         parsed.reported_by,
        "source":              "MANUAL",
        "confidence":          "CONFIRMED",
        "external_change_id":  fingerprint,
    }

    try:
        ins = db.table("core_change_log").insert(payload).execute()
        row = ins.data[0] if (ins and ins.data) else None
    except Exception as exc:
        # Handle concurrent insert unique violation (23505) idempotently
        err_msg = str(exc).lower()
        if "23505" in err_msg or "duplicate key" in err_msg or "unique" in err_msg:
            retry = (
                db.table("core_change_log")
                .select("*")
                .eq("client_id", slug)
                .eq("external_change_id", fingerprint)
                .maybe_single()
                .execute()
            )
            retry_row = retry.data if retry else None
            if isinstance(retry_row, list):
                retry_row = retry_row[0] if retry_row else None
            if retry_row:
                return _row_to_ingested(
                    retry_row,
                    client_name=display_name,
                    parser_mode=parsed.parser_mode,
                    deduplicated=True,
                )
        raise

    if not row:
        raise RuntimeError("core_change_log insert returned no data")

    return _row_to_ingested(
        row,
        client_name=display_name,
        parser_mode=parsed.parser_mode,
        deduplicated=False,
    )


def ingest_manual_optimization_text(
    db,
    text: str,
    *,
    client_hint: Optional[str] = None,
    reported_by: Optional[str] = None,
    occurred_at: Optional[datetime] = None,
    idempotency_key: Optional[str] = None,
    use_llm: bool = True,
    clients: Optional[list[dict[str, Any]]] = None,
) -> IngestedOptimization:
    """
    End-to-end free-text ingestion pipeline:
      1. Load active clients (unless supplied).
      2. Parse natural-language optimization (Claude + deterministic fallback).
      3. Persist idempotently into `core_change_log`.
    """
    active_clients = clients if clients is not None else load_active_clients(db)
    parsed = parse_optimization_text(
        text,
        active_clients,
        client_hint=client_hint,
        reported_by=reported_by,
        occurred_at=occurred_at,
        use_llm=use_llm,
    )
    if not parsed.client_id:
        raise ClientResolutionError(
            "Não foi possível identificar o cliente na mensagem. "
            "Informe o cliente no início (ex.: 'Dipua | Meta: ...')."
        )
    return persist_manual_optimization(db, parsed, idempotency_key=idempotency_key)

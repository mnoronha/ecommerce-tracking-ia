"""
AI Visibility Collector — automatic data collection via DataForSEO API.

Supports:
- Camada 1 (`collect_layer1_for_client`): ChatGPT/Gemini LLM Scraper (Standard batch),
  Google AI Mode (Standard batch), and Perplexity/Claude LLM Responses (Live),
  persisting exact API cost in `dataforseo_usage_log`, redacted responses in
  `llm_responses_raw`, and normalized visibility rows in `ai_visibility_metrics`.
- Camada 2 (`collect_for_client`): legacy LLM Mentions live endpoint.

Entry points:
  collect_layer1_for_client(client_id)  — Camada 1 (recommended / pilot default)
  collect_for_client(client_id)         — Camada 2 (legacy)
  run_weekly_for_all_clients()          — APScheduler cron (Monday 03:00 BRT)
  reset_monthly_budgets()               — APScheduler cron (1st of month 00:00 BRT)
"""

from __future__ import annotations

import json
import logging
import re
import time
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from decimal import Decimal
from typing import Any, Optional
from urllib.parse import urlsplit

from ..config import settings
from ..database import get_supabase, paginate_query
from ..services import ai_visibility as svc
from ..services.dataforseo_client import (
    LAYER1_ESTIMATED_UNIT_COST,
    LAYER1_LIVE_ENDPOINTS,
    LAYER1_STANDARD_ENDPOINTS,
    PENDING_STATUS_CODES,
    DataForSEOClient,
    DataForSEOError,
)

logger = logging.getLogger(__name__)

_PLATFORM_NORMALIZE = {
    "chatgpt":    "chatgpt",
    "gpt":        "chatgpt",
    "gemini":     "gemini",
    "bard":       "gemini",
    "ai_mode":    "ai_mode",
    "perplexity": "perplexity",
    "claude":     "claude",
    "copilot":    "copilot",
}

DEFAULT_LAYER1_SURFACES: tuple[str, ...] = ("chatgpt", "gemini", "ai_mode", "perplexity")

# Per-surface default flags (Claude is OFF by default for all clients; code preserved for opt-in)
SURFACE_DEFAULT_ENABLED: dict[str, bool] = {
    "chatgpt": True,
    "gemini": True,
    "ai_mode": True,
    "perplexity": True,
    "claude": False,
}

LAYER1_METHODOLOGY_NOTE = (
    "Coleta Camada 1 ativa em 4 superfícies: ChatGPT (Standard), Gemini (Standard), "
    "Google AI Mode (Standard) e Perplexity (Live). A superfície Claude está desativada "
    "por padrão por configuração (custo-benefício), com código preservado para reativação opt-in."
)


def _extract_client_surface_flags(config: Optional[dict]) -> dict[str, bool]:
    """Read optional per-client surface boolean flags from config (`surface_flags`, `claude_enabled`, or JSON `notes`)."""
    if not isinstance(config, dict):
        return {}
    flags: dict[str, bool] = {}

    raw_notes = config.get("notes")
    if isinstance(raw_notes, str) and raw_notes.strip().startswith("{"):
        try:
            parsed = json.loads(raw_notes)
            if isinstance(parsed, dict) and isinstance(parsed.get("surface_flags"), dict):
                for k, v in parsed["surface_flags"].items():
                    if isinstance(v, bool):
                        flags[_PLATFORM_NORMALIZE.get(str(k).lower(), str(k).lower())] = v
        except Exception:
            pass

    if isinstance(config.get("surface_flags"), dict):
        for k, v in config["surface_flags"].items():
            if isinstance(v, bool):
                flags[_PLATFORM_NORMALIZE.get(str(k).lower(), str(k).lower())] = v

    if isinstance(config.get("claude_enabled"), bool):
        flags["claude"] = config["claude_enabled"]

    return flags


def is_surface_enabled(surface: str, config: Optional[dict] = None) -> bool:
    """
    Determine whether an AI Visibility collection surface is enabled.

    Precedence:
      1. Explicit per-client flag (`surface_flags[surface]` / `claude_enabled`).
      2. For `claude`: global setting `settings.DATAFORSEO_CLAUDE_ENABLED` (default False).
      3. `SURFACE_DEFAULT_ENABLED` fallback (`claude`: False, others: True).
    """
    norm = _PLATFORM_NORMALIZE.get((surface or "").lower(), (surface or "").lower())
    client_flags = _extract_client_surface_flags(config)
    if norm in client_flags:
        return client_flags[norm]
    if norm == "claude":
        return bool(getattr(settings, "DATAFORSEO_CLAUDE_ENABLED", False))
    return SURFACE_DEFAULT_ENABLED.get(norm, True)


def resolve_enabled_surfaces(
    requested: Optional[list[str]],
    config: Optional[dict] = None,
    *,
    supported: Optional[set[str]] = None,
) -> tuple[list[str], list[str]]:
    """
    Normalize and filter requested surfaces against per-client/global flags.
    Returns `(enabled_surfaces, disabled_by_flag)`.
    """
    raw = requested or (config or {}).get("llms_to_monitor") or list(DEFAULT_LAYER1_SURFACES)
    enabled: list[str] = []
    disabled: list[str] = []
    seen: set[str] = set()
    for item in raw:
        norm = _PLATFORM_NORMALIZE.get(str(item).lower(), str(item).lower())
        if norm in seen:
            continue
        seen.add(norm)
        if supported is not None and norm not in supported:
            continue
        if is_surface_enabled(norm, config):
            enabled.append(norm)
        else:
            disabled.append(norm)
    return enabled, disabled

_CONTACT_EMAIL_RE = re.compile(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}")
_CONTACT_PHONE_RE = re.compile(r"(?<!\w)(?:\+?55[ .-]?)?(?:\(\d{2}\)|\d{2})[ .-]?9?\d{4}[- .]\d{4}(?!\w)")
_MARKDOWN_LINK_RE = re.compile(r"\[[^\]]*\]\((https?://[^\s)]+)\)")
_RESPONSE_FIELDS = ("items", "markdown", "search_results", "citations")


# ── Internal helpers ──────────────────────────────────────────────────────────

def redact_pii(text: str) -> str:
    if not text:
        return ""
    return _CONTACT_PHONE_RE.sub("[telefone suprimido]", _CONTACT_EMAIL_RE.sub("[e-mail suprimido]", text))


def _extract_links_and_text(result_list: list) -> tuple[str, list[str]]:
    """Extract concatenated redacted response text and cited URLs from DataForSEO Layer 1 task result."""
    text_parts: list[str] = []
    urls: list[str] = []

    def _walk(val: Any) -> None:
        if isinstance(val, list):
            for item in val:
                _walk(item)
        elif isinstance(val, dict):
            for key in ("url", "link", "href"):
                u = val.get(key)
                if isinstance(u, str) and u.startswith(("http://", "https://")):
                    urls.append(u)
            for key in ("markdown", "text", "description", "title"):
                t = val.get(key)
                if isinstance(t, str) and t.strip():
                    text_parts.append(t.strip())
            for k, v in val.items():
                if k not in ("url", "link", "href", "markdown", "text", "description", "title"):
                    _walk(v)
        elif isinstance(val, str):
            for m in _MARKDOWN_LINK_RE.finditer(val):
                urls.append(m.group(1))

    for item in result_list:
        if not isinstance(item, dict):
            continue
        for field in _RESPONSE_FIELDS:
            if item.get(field):
                _walk(item[field])

    raw_text = "\n".join(dict.fromkeys(text_parts))
    clean_text = redact_pii(raw_text)
    dedup_urls = list(dict.fromkeys(urls))
    return clean_text, dedup_urls


_URL_STRIP_RE = re.compile(r"https?://\S+", re.IGNORECASE)


def _detect_brand_mention(
    clean_text: str,
    cited_urls: list[str],
    brand_names: list[str],
    own_domain: str,
) -> tuple[bool, Optional[str]]:
    """
    Detect whether the brand name/alias (using strict word boundaries outside URLs,
    min length 3) or own domain appears in the Layer 1 response.
    """
    clean_domain = (
        own_domain.lower().removeprefix("https://").removeprefix("http://").removeprefix("www.").rstrip("/")
    )
    domain_cited = any(
        (urlsplit(u).hostname or "").lower().removeprefix("www.") == clean_domain
        for u in cited_urls
    )
    text_no_urls = _URL_STRIP_RE.sub(" ", clean_text or "")
    snippet: Optional[str] = None
    name_hit = False
    for name in brand_names:
        cleaned = (name or "").strip()
        if len(cleaned) < 3:
            continue
        pattern = re.compile(rf"(?<!\w){re.escape(cleaned)}(?!\w)", re.IGNORECASE)
        m = pattern.search(text_no_urls)
        if m:
            name_hit = True
            start = max(0, m.start() - 120)
            end = min(len(text_no_urls), m.end() + 200)
            snippet = text_no_urls[start:end].strip()
            break

    if not snippet and domain_cited:
        snippet = f"Domínio citado: {clean_domain}"

    return (name_hit or domain_cited), snippet


def _get_config(client_id: str) -> Optional[dict]:
    rows = (
        get_supabase()
        .table("dataforseo_configs")
        .select("*")
        .eq("client_id", client_id)
        .limit(1)
        .execute()
    ).data
    return rows[0] if rows else None


def _get_active_prompts(client_id: str) -> list[dict]:
    sb = get_supabase()
    return paginate_query(lambda: (
        sb
        .table("ai_visibility_prompts")
        .select("id,prompt_text,category,intent,notes")
        .eq("client_id", client_id)
        .eq("is_active", True)
    ))


def _get_own_brand_and_domain(client_id: str) -> tuple[Optional[dict], Optional[str]]:
    sb = get_supabase()

    brand_rows = (
        sb.table("ai_visibility_brands")
        .select("brand_name,website_url,brand_aliases")
        .eq("client_id", client_id)
        .eq("is_own_brand", True)
        .limit(1)
        .execute()
    ).data
    brand = brand_rows[0] if brand_rows else None

    domain: Optional[str] = None
    if brand and brand.get("website_url"):
        domain = (
            brand["website_url"]
            .removeprefix("https://")
            .removeprefix("http://")
            .rstrip("/")
        )

    if not domain:
        client_rows = (
            sb.table("clients")
            .select("woo_store_url,search_console_site_url,shopify_store_domain,shopify_domain")
            .eq("id", client_id)
            .limit(1)
            .execute()
        ).data
        if client_rows:
            c = client_rows[0]
            for cand in (
                c.get("woo_store_url"),
                c.get("search_console_site_url"),
                c.get("shopify_store_domain"),
                c.get("shopify_domain"),
            ):
                if cand:
                    raw = str(cand).strip().removeprefix("sc-domain:").strip()
                    host = (urlsplit(raw if "://" in raw else f"https://{raw}").hostname or "").strip()
                    if host:
                        domain = host
                        break

    return brand, domain


def _check_budget(config: dict, estimated_cost: float) -> bool:
    budget = float(config.get("budget_monthly_usd") or 50.0)
    used = float(config.get("budget_used_this_month") or 0.0)
    return (used + estimated_cost) <= budget


def _log_usage(
    client_id: str,
    run_id: str,
    endpoint: str,
    units: int,
    cost_usd: float,
    api_status_code: Optional[int] = None,
    api_task_id: Optional[str] = None,
) -> None:
    try:
        row: dict[str, Any] = {
            "client_id": client_id,
            "collection_run_id": run_id,
            "endpoint": endpoint,
            "request_units": units,
            "cost_usd": round(float(cost_usd), 6),
        }
        if api_status_code is not None:
            row["api_status_code"] = int(api_status_code)
        if api_task_id:
            row["api_task_id"] = str(api_task_id)
        get_supabase().table("dataforseo_usage_log").insert(row).execute()
    except Exception as exc:
        logger.warning("dataforseo collector: usage log failed: %s", exc)


def _update_config_after_run(client_id: str, cost_usd: float, status: str) -> None:
    sb = get_supabase()
    try:
        current = _get_config(client_id)
        current_used = float((current or {}).get("budget_used_this_month") or 0)
        sb.table("dataforseo_configs").update({
            "budget_used_this_month": round(current_used + float(cost_usd), 6),
            "last_collection_at": datetime.now(timezone.utc).isoformat(),
            "last_collection_status": status,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }).eq("client_id", client_id).execute()
    except Exception as exc:
        logger.warning("dataforseo collector: config update failed: %s", exc)


def _persist_layer1_observation(
    sb,
    *,
    client_id: str,
    prompt_id: str,
    prompt_text: str,
    platform: str,
    run_id: str,
    today: str,
    task_result: list,
    brand_names: list[str],
    own_domain: str,
    api_source: str,
    collection_location_code: int | None = None,
) -> bool:
    clean_text, cited_urls = _extract_links_and_text(task_result)
    mentioned, snippet = _detect_brand_mention(clean_text, cited_urls, brand_names, own_domain)
    word_count = len(clean_text.split()) if clean_text else None
    cited_payload = [{"url": u} for u in cited_urls[:25]] if cited_urls else None

    metric_row = (
        sb.table("ai_visibility_metrics")
        .upsert(
            {
                "client_id": client_id,
                "prompt_id": prompt_id,
                "date": today,
                "platform": platform,
                "own_brand_mentioned": mentioned,
                "own_brand_position": 1 if mentioned else None,
                "own_brand_sentiment": "neutral" if mentioned else None,
                "own_brand_context": (snippet or "")[:1000] or None,
                "import_id": run_id,
                "response_includes_links": bool(cited_urls),
                "context_snippets": [snippet[:500]] if snippet else None,
                "cited_sources": cited_payload,
                "response_word_count": word_count,
                "response_text": clean_text[:2000] or None,
                **({"collection_location_code": collection_location_code} if collection_location_code else {}),
            },
            on_conflict="client_id,prompt_id,date,platform",
        )
        .execute()
    ).data

    if clean_text and metric_row:
        try:
            sb.table("llm_responses_raw").insert({
                "client_id": client_id,
                "collection_run_id": run_id,
                "metric_id": metric_row[0].get("id"),
                "llm_platform": platform,
                "prompt_text": prompt_text,
                "response_text": clean_text[:4000],
                "response_date": today,
                "api_source": api_source,
            }).execute()
        except Exception as exc:
            logger.warning("dataforseo collector: raw response insert failed: %s", exc)
    return True


# ── Camada 1 Public API ───────────────────────────────────────────────────────

def _claim_weekly_collection(sb, client_id: str, now: datetime) -> str | None:
    """Fail closed on unresolved paid work and never retry a claimed weekly run."""
    existing = paginate_query(lambda: sb.table("ai_visibility_imports").select("id")
                              .eq("client_id", client_id).eq("source_type", "api_layer1")
                              .eq("status", "pending"))
    if existing:
        return "unresolved_layer1_import"

    local = now.astimezone(ZoneInfo("America/Sao_Paulo"))
    week_start = (local - timedelta(days=local.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    charged = paginate_query(lambda: sb.table("dataforseo_usage_log").select("id")
                             .eq("client_id", client_id).like("endpoint", "layer1:%")
                             .gt("cost_usd", 0).gte("created_at", week_start.isoformat()))
    if charged:
        return "layer1_already_charged_this_week"

    year, week, _ = local.isocalendar()
    key = f"dataforseo_layer1:{client_id}:{year}-W{week:02d}"
    try:
        sb.table("core_job_runs").insert({
            "run_key": key, "job_type": "dataforseo_layer1_weekly_claim", "status": "SUCCEEDED",
            "started_at": now.isoformat(), "finished_at": now.isoformat(),
        }).execute()
    except Exception as exc:
        if getattr(exc, "code", None) == "23505":
            return "layer1_already_claimed_this_week"
        return "layer1_claim_unavailable"
    return None


def collect_layer1_for_client(
    client_id: str,
    *,
    platforms: Optional[list[str]] = None,
    budget_cap_usd: Optional[float] = None,
    wait_seconds: int = 180,
    poll_interval: int = 15,
    force: bool = False,
    weekly: bool = False,
) -> dict[str, Any]:
    """
    Execute Camada 1 (Presença nas respostas) for a single client:
      - Standard batch queue for `chatgpt`, `gemini`, `ai_mode`
      - Live endpoints for `perplexity` (and optional `claude`)
    Enforces hard budget cap & live balance check before spending, redacts PII,
    and records actual USD cost returned by DataForSEO in `dataforseo_usage_log`.
    """
    sb = get_supabase()
    config = _get_config(client_id)
    if not config:
        return {"error": "not_configured", "client_id": client_id}
    if not config.get("is_enabled") and not force:
        return {"error": "disabled", "client_id": client_id}

    prompts = _get_active_prompts(client_id)
    if not prompts:
        return {"error": "no_prompts", "client_id": client_id}

    brand, domain = _get_own_brand_and_domain(client_id)
    if not domain:
        return {"error": "no_domain", "client_id": client_id}

    brand_names: list[str] = []
    if brand:
        if brand.get("brand_name"):
            brand_names.append(brand["brand_name"])
        for alias in brand.get("brand_aliases") or []:
            if alias:
                brand_names.append(str(alias))

    supported_layer1 = set(LAYER1_STANDARD_ENDPOINTS) | set(LAYER1_LIVE_ENDPOINTS)
    modes, disabled_modes = resolve_enabled_surfaces(
        platforms,
        config,
        supported=supported_layer1,
    )
    if disabled_modes:
        logger.info(
            "dataforseo layer1: client=%s skipped disabled surface(s) by config flag: %s",
            client_id,
            ",".join(disabled_modes),
        )
    if not modes:
        return {"error": "no_supported_modes", "disabled_modes": disabled_modes, "client_id": client_id}

    location_code = int(config.get("location_code") or 2076)
    language_code = str(config.get("language_code") or "pt")

    est_cost = DataForSEOClient.estimate_layer1_cost(len(prompts), modes)
    monthly_remaining = max(
        0.0,
        float(config.get("budget_monthly_usd") or 50.0)
        - float(config.get("budget_used_this_month") or 0.0),
    )
    effective_cap = monthly_remaining if budget_cap_usd is None else min(monthly_remaining, float(budget_cap_usd))
    if force and budget_cap_usd is not None:
        effective_cap = float(budget_cap_usd)

    if not force and not _check_budget(config, est_cost):
        return {"error": "budget_exceeded", "estimated_cost": est_cost, "client_id": client_id}

    try:
        dfs = DataForSEOClient()
        live_balance = float(dfs.get_user_balance())
    except DataForSEOError as exc:
        return {"error": str(exc), "client_id": client_id}

    effective_cap = min(effective_cap, live_balance)
    if live_balance < est_cost or live_balance <= 0:
        logger.warning("dataforseo layer1: insufficient balance for full run (required=%.6f available=%.6f)",
                       est_cost, live_balance)
        return {"error": "insufficient_balance", "balance_usd": live_balance,
                "estimated_cost": est_cost, "client_id": client_id}
    if effective_cap < est_cost or effective_cap <= 0:
        return {"error": "budget_exceeded", "estimated_cost": est_cost, "client_id": client_id}
    if weekly:
        claim_error = _claim_weekly_collection(sb, client_id, datetime.now(timezone.utc))
        if claim_error:
            return {"error": claim_error, "client_id": client_id}

    today = date.today().isoformat()
    run_record = svc.create_import_record(
        client_id=client_id,
        period_start=today,
        period_end=today,
        source="dataforseo",
    )
    run_id = run_record["id"]
    try:
        sb.table("ai_visibility_imports").update({
            "source_type": "api_layer1",
            "llms_queried": modes,
        }).eq("id", run_id).execute()
    except Exception:
        pass

    prompts_by_text = {p["prompt_text"]: p["id"] for p in prompts}
    keywords = [p["prompt_text"] for p in prompts]
    local_keywords = {
        p["prompt_text"] for p in prompts
        if p.get("notes") == "norolabs_baseline:local"
    }
    municipal_locations = (
        {"gemini": 1001771, "ai_mode": 1001771}
        if brand and (brand.get("website_url") or "").rstrip("/") == "https://norolabs.com.br"
        else {}
    )

    total_spent = Decimal("0")
    processed = 0
    skipped = 0
    errors: list[str] = []
    all_task_ids: list[str] = []
    pending_tasks: list[dict[str, str]] = []

    # 1. Submit Standard modes in batches (`chatgpt`, `gemini`, `ai_mode`)
    for mode in modes:
        if mode not in LAYER1_STANDARD_ENDPOINTS:
            continue
        est_batch = len(keywords) * LAYER1_ESTIMATED_UNIT_COST.get(mode, 0.0012)
        if float(total_spent) + est_batch > effective_cap:
            errors.append(f"{mode}: skipped_budget_cap")
            continue
        try:
            overrides = (
                {"keyword_locations": dict.fromkeys(local_keywords, municipal_locations[mode])}
                if mode in municipal_locations and local_keywords else {}
            )
            env = dfs.post_layer1_standard_batch(
                mode,
                keywords,
                location_code=location_code,
                language_code=language_code,
                **overrides,
            )
            batch_cost = Decimal(str(env.get("cost") or "0"))
            total_spent += batch_cost
            tasks = env.get("tasks") or []
            task_ids = [t["id"] for t in tasks if t.get("id")]
            all_task_ids.extend(task_ids)
            _log_usage(
                client_id,
                run_id,
                f"layer1:{mode}:task_post",
                len(tasks),
                float(batch_cost),
                api_status_code=env.get("status_code"),
                api_task_id=task_ids[0] if task_ids else None,
            )
            for idx, t in enumerate(tasks):
                tid = t.get("id")
                kw = (t.get("data") or {}).get("keyword") or (keywords[idx] if idx < len(keywords) else "")
                pid = prompts_by_text.get(kw)
                sc = t.get("status_code")
                local_code = municipal_locations.get(mode) if kw in local_keywords else None
                if tid and pid and sc in (20000, 20100):
                    if sc == 20000 and t.get("result"):
                        _persist_layer1_observation(
                            sb,
                            client_id=client_id,
                            prompt_id=pid,
                            prompt_text=kw,
                            platform=mode,
                            run_id=run_id,
                            today=today,
                            task_result=t["result"],
                            brand_names=brand_names,
                            own_domain=domain,
                            api_source=f"dataforseo_{mode}_standard",
                            collection_location_code=local_code,
                        )
                        processed += 1
                    else:
                        pending_tasks.append({"mode": mode, "task_id": tid, "prompt_id": pid, "prompt_text": kw,
                                              "location_code": local_code})
                else:
                    skipped += 1
        except DataForSEOError as exc:
            errors.append(f"{mode}: {exc}")
            logger.warning("dataforseo layer1 standard %s failed: %s", mode, exc)

    # 2. Execute Live modes (`perplexity`, optional `claude`) per prompt with strict cap check
    for mode in modes:
        if mode not in LAYER1_LIVE_ENDPOINTS:
            continue
        unit_est = LAYER1_ESTIMATED_UNIT_COST.get(mode, 0.01)
        for p in prompts:
            if float(total_spent) + unit_est > effective_cap:
                errors.append(f"{mode}: stopped_budget_cap")
                break
            try:
                env = dfs.query_layer1_live(mode, p["prompt_text"])
                call_cost = Decimal(str(env.get("cost") or "0"))
                total_spent += call_cost
                task = (env.get("tasks") or [{}])[0]
                tid = task.get("id")
                if tid:
                    all_task_ids.append(tid)
                _log_usage(
                    client_id,
                    run_id,
                    f"layer1:{mode}:live",
                    1,
                    float(call_cost),
                    api_status_code=task.get("status_code"),
                    api_task_id=tid,
                )
                if task.get("status_code") == 20000 and task.get("result"):
                    _persist_layer1_observation(
                        sb,
                        client_id=client_id,
                        prompt_id=p["id"],
                        prompt_text=p["prompt_text"],
                        platform=mode,
                        run_id=run_id,
                        today=today,
                        task_result=task["result"],
                        brand_names=brand_names,
                        own_domain=domain,
                        api_source=f"dataforseo_{mode}_live",
                    )
                    processed += 1
                else:
                    skipped += 1
            except DataForSEOError as exc:
                errors.append(f"{mode}: {exc}")
                skipped += 1

    # 3. Poll Standard pending tasks until done or wait_seconds elapsed
    if pending_tasks and wait_seconds > 0:
        deadline = time.monotonic() + wait_seconds
        remaining = list(pending_tasks)
        while remaining and time.monotonic() < deadline:
            still_pending: list[dict[str, str]] = []
            for item in remaining:
                try:
                    env = dfs.get_layer1_standard_result(item["mode"], item["task_id"])
                    task = (env.get("tasks") or [{}])[0]
                    sc = task.get("status_code")
                    if sc in PENDING_STATUS_CODES:
                        still_pending.append(item)
                        continue
                    if sc == 20000 and task.get("result"):
                        _persist_layer1_observation(
                            sb,
                            client_id=client_id,
                            prompt_id=item["prompt_id"],
                            prompt_text=item["prompt_text"],
                            platform=item["mode"],
                            run_id=run_id,
                            today=today,
                            task_result=task["result"],
                            brand_names=brand_names,
                            own_domain=domain,
                            api_source=f"dataforseo_{item['mode']}_standard",
                            collection_location_code=item.get("location_code"),
                        )
                        processed += 1
                    else:
                        skipped += 1
                except Exception as exc:
                    logger.warning("dataforseo layer1 poll failed (%s): %s", item["task_id"], exc)
                    still_pending.append(item)
            remaining = still_pending
            if remaining and time.monotonic() < deadline:
                time.sleep(min(poll_interval, max(1.0, deadline - time.monotonic())))
        if remaining:
            skipped += len(remaining)
            errors.append(f"pending_timeout:{len(remaining)}")

    spent_float = round(float(total_spent), 6)
    status_label = "ok" if processed > 0 else "error"
    _update_config_after_run(client_id, spent_float, status_label)

    svc.complete_import(
        import_id=run_id,
        rows_processed=processed,
        rows_skipped=skipped,
        errors=errors,
    )
    try:
        sb.table("ai_visibility_imports").update({
            "collection_cost_usd": spent_float,
            "api_task_ids": all_task_ids[:200],
        }).eq("id", run_id).execute()
    except Exception:
        pass

    try:
        svc.recalc_monthly_summary(client_id, today)
    except Exception as exc:
        logger.warning("dataforseo: monthly summary recalc failed: %s", exc)

    logger.info(
        "dataforseo layer1: client=%s processed=%d skipped=%d cost_usd=%.6f",
        client_id,
        processed,
        skipped,
        spent_float,
    )
    return {
        "run_id": run_id,
        "client_id": client_id,
        "modes": modes,
        "processed": processed,
        "skipped": skipped,
        "cost_usd": spent_float,
        "errors": errors,
    }


# ── Camada 2 (Legacy LLM Mentions) ────────────────────────────────────────────

def _parse_and_write(
    response_data: dict,
    client_id: str,
    run_id: str,
    prompts_by_text: dict[str, str],
) -> tuple[int, int]:
    """Parse DataForSEO LLM mentions response and write metrics. Returns (processed, skipped)."""
    sb = get_supabase()
    today = date.today().isoformat()
    tasks = response_data.get("tasks") or []
    processed, skipped = 0, 0

    for task in tasks:
        for result in task.get("result") or []:
            keyword = result.get("keyword") or ""
            platform = _PLATFORM_NORMALIZE.get(
                (result.get("platform") or "").lower(),
                (result.get("platform") or "").lower(),
            )

            if not keyword or not platform:
                skipped += 1
                continue

            prompt_id = prompts_by_text.get(keyword)
            if not prompt_id:
                skipped += 1
                continue

            for item in result.get("items") or []:
                if item.get("type") != "llm_mention":
                    continue

                mentioned = bool(item.get("mentioned", False))
                position = item.get("position")
                context = redact_pii((item.get("context") or item.get("context_snippet") or "")[:1000])
                response_txt = redact_pii((item.get("response_text") or "")[:2000])
                cited = item.get("cited_sources") or None
                word_count = item.get("response_word_count") or item.get("word_count") or None

                raw_sentiment = (item.get("sentiment") or "").lower().strip()
                sentiment = raw_sentiment if raw_sentiment in ("positive", "negative", "neutral") else None

                try:
                    metric_row = (
                        sb.table("ai_visibility_metrics").upsert({
                            "client_id": client_id,
                            "prompt_id": prompt_id,
                            "date": today,
                            "platform": platform,
                            "own_brand_mentioned": mentioned,
                            "own_brand_position": position,
                            "own_brand_sentiment": sentiment,
                            "own_brand_context": context or None,
                            "import_id": run_id,
                            "context_snippets": [context] if context else None,
                            "cited_sources": cited,
                            "response_word_count": word_count,
                            "response_text": response_txt or None,
                        }, on_conflict="client_id,prompt_id,date,platform")
                        .execute()
                    ).data

                    if response_txt and metric_row:
                        try:
                            sb.table("llm_responses_raw").insert({
                                "client_id": client_id,
                                "collection_run_id": run_id,
                                "metric_id": metric_row[0].get("id"),
                                "llm_platform": platform,
                                "prompt_text": keyword,
                                "response_text": response_txt,
                                "response_date": today,
                            }).execute()
                        except Exception:
                            pass

                    processed += 1
                except Exception as exc:
                    logger.warning(
                        "dataforseo collector: metric upsert failed [%s/%s]: %s",
                        keyword, platform, exc,
                    )
                    skipped += 1

    return processed, skipped


def collect_for_client(client_id: str, *, force: bool = False) -> dict:
    """Run one DataForSEO Layer 2 (LLM Mentions) collection for a single client."""
    sb = get_supabase()
    config = _get_config(client_id)

    if not config:
        return {"error": "not_configured", "client_id": client_id}
    if not config.get("is_enabled") and not force:
        return {"error": "disabled", "client_id": client_id}

    prompts = _get_active_prompts(client_id)
    if not prompts:
        return {"error": "no_prompts", "client_id": client_id}

    _brand, domain = _get_own_brand_and_domain(client_id)
    if not domain:
        return {"error": "no_domain", "client_id": client_id}

    llms, disabled_llms = resolve_enabled_surfaces(
        config.get("llms_to_monitor") or ["chatgpt", "gemini", "perplexity"],
        config,
    )
    if disabled_llms:
        logger.info(
            "dataforseo layer2: client=%s skipped disabled surface(s) by config flag: %s",
            client_id,
            ",".join(disabled_llms),
        )
    if not llms:
        return {"error": "no_supported_modes", "disabled_modes": disabled_llms, "client_id": client_id}
    location_code = config.get("location_code") or 2076
    language_code = config.get("language_code") or "pt"
    est_cost = DataForSEOClient.estimate_cost(len(prompts), len(llms))

    if not force and not _check_budget(config, est_cost):
        logger.warning("dataforseo: client %s over budget (est. $%.4f)", client_id, est_cost)
        sb.table("dataforseo_configs").update({
            "last_collection_status": "budget_exceeded",
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }).eq("client_id", client_id).execute()
        return {"error": "budget_exceeded", "estimated_cost": est_cost, "client_id": client_id}

    today = date.today().isoformat()
    run_record = svc.create_import_record(
        client_id=client_id,
        period_start=today,
        period_end=today,
        source="dataforseo",
    )
    run_id = run_record["id"]
    try:
        sb.table("ai_visibility_imports").update({
            "source_type": "api",
            "llms_queried": llms,
        }).eq("id", run_id).execute()
    except Exception:
        pass

    keywords = [p["prompt_text"] for p in prompts]
    prompts_by_text = {p["prompt_text"]: p["id"] for p in prompts}

    try:
        dfs = DataForSEOClient()
        response = dfs.get_llm_mentions(
            keywords=keywords,
            target_domain=domain,
            location_code=location_code,
            language_code=language_code,
            llms=llms,
        )
    except DataForSEOError as exc:
        svc.fail_import(run_id, str(exc))
        _update_config_after_run(client_id, 0, "error")
        logger.error("dataforseo: API error for client %s: %s", client_id, exc)
        return {"error": str(exc), "run_id": run_id, "client_id": client_id}

    processed, skipped = _parse_and_write(response, client_id, run_id, prompts_by_text)

    task_ids = [t.get("id") for t in (response.get("tasks") or []) if t.get("id")]
    actual_cost = float(response.get("cost") if response.get("cost") is not None else est_cost)
    _log_usage(client_id, run_id, "llm_mentions", len(keywords) * len(llms), actual_cost)
    _update_config_after_run(client_id, actual_cost, "ok")

    svc.complete_import(
        import_id=run_id,
        rows_processed=processed,
        rows_skipped=skipped,
        errors=[],
    )
    try:
        sb.table("ai_visibility_imports").update({
            "collection_cost_usd": actual_cost,
            "api_task_ids": task_ids,
        }).eq("id", run_id).execute()
    except Exception:
        pass

    try:
        svc.recalc_monthly_summary(client_id, today)
    except Exception as exc:
        logger.warning("dataforseo: monthly summary recalc failed: %s", exc)

    return {
        "run_id": run_id,
        "processed": processed,
        "skipped": skipped,
        "cost_usd": actual_cost,
        "client_id": client_id,
    }


WEEKLY_LAYER1_MAX_USD = Decimal("0.50")
WEEKLY_LAYER1_BALANCE_WARNING_WEEKS = 4
WEEKLY_LAYER1_SURFACES = ("chatgpt", "gemini", "ai_mode", "perplexity")


def run_weekly_for_all_clients() -> dict:
    """Preflight the entire weekly batch before submitting any billable tasks."""
    try:
        sb = get_supabase()
        configs = paginate_query(lambda: sb.table("dataforseo_configs").select("*").eq("is_enabled", True))
        plan = []
        for config in configs:
            client_id = config["client_id"]
            modes, _ = resolve_enabled_surfaces(
                list(WEEKLY_LAYER1_SURFACES), config, supported=set(WEEKLY_LAYER1_SURFACES)
            )
            count = len(_get_active_prompts(client_id))
            if modes and count:
                estimate = Decimal(str(DataForSEOClient.estimate_layer1_cost(count, modes)))
                plan.append((client_id, modes, estimate))
        estimated_total = sum((row[2] for row in plan), Decimal("0"))
        if estimated_total > WEEKLY_LAYER1_MAX_USD:
            logger.warning("dataforseo weekly: estimated spend exceeds the batch limit")
            return {"clients": 0, "rows": 0, "errors": ["weekly_batch_budget_exceeded"]}
        warnings = []
        if plan:
            balance = DataForSEOClient().get_user_balance()
            warning_threshold = estimated_total * WEEKLY_LAYER1_BALANCE_WARNING_WEEKS
            if balance < warning_threshold:
                warning = (
                    f"DataForSEO: saldo US$ {balance:.6f} abaixo de "
                    f"US$ {warning_threshold:.3f} para {WEEKLY_LAYER1_BALANCE_WARNING_WEEKS} semanas "
                    f"(lote estimado em US$ {estimated_total:.3f})."
                )
                logger.warning("%s", warning)
                warnings.append(warning)
            if balance < estimated_total:
                logger.warning("dataforseo weekly: balance insufficient for the entire batch")
                return {"clients": 0, "rows": 0, "errors": ["weekly_batch_insufficient_balance"], "warnings": warnings}

        total_rows = 0
        remaining = WEEKLY_LAYER1_MAX_USD
        errors: list[str] = []
        for client_id, modes, estimate in plan:
            if estimate > remaining:
                errors.append("weekly_batch_budget_exhausted")
                break
            result = collect_layer1_for_client(
                client_id, platforms=modes, weekly=True, budget_cap_usd=float(estimate)
            )
            remaining -= Decimal(str(result.get("cost_usd") or 0))
            if result.get("error"):
                errors.append(f"{client_id}: {result['error']}")
            else:
                total_rows += int(result.get("processed") or 0)

        return {"clients": len(plan), "rows": total_rows, "errors": errors, "warnings": warnings}
    except Exception as exc:
        logger.error("dataforseo weekly failed: %s", type(exc).__name__)
        return {"clients": 0, "rows": 0, "errors": [type(exc).__name__]}


def reset_monthly_budgets() -> dict:
    """APScheduler entry point: reset budget_used_this_month on the 1st of each month."""
    try:
        res = get_supabase().table("dataforseo_configs").update({
            "budget_used_this_month": 0,
            "budget_reset_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }).execute()
        rows = len(res.data or [])
        logger.info("dataforseo: monthly budgets reset for all clients (rows=%d)", rows)
        return {"clients": rows, "rows": rows, "errors": []}
    except Exception as exc:
        logger.error("dataforseo: budget reset failed: %s", exc)
        return {"clients": 0, "rows": 0, "error": f"{type(exc).__name__}: {exc}"}

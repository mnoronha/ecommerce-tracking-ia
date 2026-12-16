"""Internal pilot plans and read-only measurement from stored observations."""

from collections import defaultdict
from functools import lru_cache
import json
import os
from pathlib import Path
import re
from statistics import mean
from urllib.parse import urlsplit

from ...database import paginate_query
from ..ai_visibility_collector import redact_pii
from ..client_memory import check_text_against_blocked_claims, list_memory
from .anvisa import is_anvisa_compliant
from .cfm import is_cfm_compliant
from .checks import classify_prompt_intent
from .models import COLLECTION_VARIATION_NOTE
from .source_map import (
    PLATFORM_LABELS,
    SOURCE_CATEGORY_LABELS,
    _REFUSAL_MARKERS,
    classify_source_domain,
    clean_url,
    friendly_domain_name,
)

_LOCATIONS = {2076: "Brasil", 1001773: "São Paulo (cidade)", 1001771: "São José do Rio Preto (cidade)"}
_MENTION_NAMES = {
    "lk-sneakers": ("Palm Tree 48", "Juicy Sneakers", "Artwalk", "Maze", "Sneakers New", "Droper", "Your ID", "New Balance", "Nike"),
    "enutri-4sph": ("Drogasil", "Droga Raia", "Nutrição Total", "Nutrine", "HNutri", "Nestlé", "Danone", "Fresenius Kabi", "Amazon", "Mercado Livre"),
    "clinica-tarcio-caetano": ("CFM", "Cremesp", "SBCP", "Doctoralia"),
}


@lru_cache(maxsize=1)
def _pilot_plans() -> dict:
    return json.loads(Path(__file__).with_name("pilot_plans.json").read_text(encoding="utf-8"))


def _metrics(sb, client_id: str, *, start: str | None = None, day: str | None = None) -> list[dict]:
    def query():
        builder = (sb.table("ai_visibility_metrics")
                   .select("id,date,prompt_id,platform,collection_location_code,own_brand_mentioned,response_text,cited_sources")
                   .eq("client_id", client_id))
        if start:
            builder = builder.gte("date", start)
        if day:
            builder = builder.eq("date", day)
        return builder.order("date").order("id")

    return paginate_query(query)


def _valid(row: dict) -> bool:
    body = (row.get("response_text") or "").strip().lower()
    return bool(body) and not any(marker in body for marker in _REFUSAL_MARKERS)


def _location(code: int | None) -> str:
    return _LOCATIONS.get(code, f"Código {code}" if code else "localização não registrada")


def _prompts(sb, client_id: str) -> list[dict]:
    return paginate_query(lambda: sb.table("ai_visibility_prompts")
                          .select("id,prompt_text,category,intent").eq("client_id", client_id).order("id"))


def stored_report_methodology(sb, client: dict, collection_day: str | None, rounds: list[dict]) -> tuple[str, str]:
    if not collection_day:
        return "Ainda não há uma data de coleta confirmada para descrever a amostra.", ""
    cid = str(client["id"])
    rows = [row for row in _metrics(sb, cid, day=collection_day) if _valid(row)]
    prompts = {str(row["id"]): row for row in _prompts(sb, cid)}
    known = [row for row in rows if str(row["prompt_id"]) in prompts]
    non_brand = sum(
        classify_prompt_intent(
            prompts[str(row["prompt_id"])].get("category"),
            prompts[str(row["prompt_id"])].get("intent"),
            prompts[str(row["prompt_id"])].get("prompt_text") or "",
            [client.get("name") or ""],
        ) != "marca"
        for row in known
    )
    locations = defaultdict(set)
    for row in rows:
        locations[row["platform"]].add(_location(row.get("collection_location_code")))
    if not locations:
        return "Ainda não há respostas válidas para descrever esta rodada.", ""
    configs = paginate_query(
        lambda: sb.table("dataforseo_configs").select("location_code").eq("client_id", cid),
        order_by=None, page_size=1, max_pages=1,
    )
    configured = _location((configs[0].get("location_code") or 2076)) if configs else None
    public_locations = {
        key: sorted((values - {_location(None)}) or ({configured} if configured else set()))
        for key, values in locations.items()
    }
    surfaces = "; ".join(
        f"{PLATFORM_LABELS.get(key, key)} — {', '.join(values)}" if values else PLATFORM_LABELS.get(key, key)
        for key, values in sorted(public_locations.items())
    )
    technical = "; ".join(f"{PLATFORM_LABELS.get(key, key)} — {', '.join(sorted(values))}"
                          for key, values in sorted(locations.items()))
    scope = f", {non_brand} sem a marca" if len(known) == len(rows) else ""
    responses = "foi analisada 1 resposta válida" if len(rows) == 1 else f"foram analisadas {len(rows)} respostas válidas"
    day, month, year = collection_day[8:10], collection_day[5:7], collection_day[:4]
    historical = f" A presença média considera {len(rounds)} coletas gravadas." if len(rounds) > 1 else ""
    excluded = " Claude ficou fora desta rodada." if "claude" not in locations else ""
    customer_note = (
        f"Na rodada de {day}/{month}/{year}, {responses}{scope}. "
        f"Superfícies e localização da consulta: {surfaces}.{excluded}{historical} {COLLECTION_VARIATION_NOTE}"
    )
    technical_note = (
        f"Localização nos registros da rodada: {technical}. "
        f"Configuração do coletor usada na ausência de metadados: {configured or 'indisponível'}."
    )
    return customer_note, technical_note


def _sources(row: dict, own_host: str) -> tuple[list[dict], bool]:
    domains = {}
    own_link = False
    for source in row.get("cited_sources") or []:
        raw_url = source.get("url") if isinstance(source, dict) else source
        if not isinstance(raw_url, str):
            continue
        domain, url = clean_url(raw_url)
        if not domain or not url:
            continue
        if own_host and (domain == own_host or domain.endswith("." + own_host)):
            own_link = True
            continue
        category = classify_source_domain(domain, [url])
        domains[domain] = {"name": friendly_domain_name(domain), "domain": domain,
                           "type": SOURCE_CATEGORY_LABELS[category]}
    return list(domains.values()), own_link


def round_source_counts(sb, client_id: str, domain: str, rounds: list[dict]) -> list[dict]:
    host = (urlsplit(f"//{domain}").hostname or "").removeprefix("www.")
    if not host:
        return []
    counts = []
    for item in rounds:
        rows = [row for row in _metrics(sb, client_id, day=item["date"]) if _valid(row)]
        if rows:
            counts.append({"date": item["date"], "total": len(rows),
                           "cited": sum(_sources(row, host)[1] for row in rows)})
    return counts


def _series(rows: list[dict], own_host: str, names: tuple[str, ...]) -> tuple[list[dict], list[dict]]:
    by_date = defaultdict(list)
    missed = []
    for row in rows:
        if not _valid(row) or row.get("own_brand_mentioned") is None:
            continue
        sources, own_link = _sources(row, own_host)
        by_date[row["date"]].append({
            "surface": PLATFORM_LABELS.get(row["platform"], row["platform"]),
            "location": _location(row.get("collection_location_code")),
            "mentioned": row["own_brand_mentioned"],
            "own_source": own_link,
        })
        if not row["own_brand_mentioned"]:
            body = re.sub(r"https?://[^\s<>)]+", " ", row["response_text"], flags=re.IGNORECASE)
            mentions = [name for name in names if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", body, re.IGNORECASE)]
            missed.append({"date": row["date"], "surface": by_date[row["date"]][-1]["surface"],
                           "mentions": mentions, "sources": sources, "own_source": own_link})
    rounds = [{"date": day, "total": len(items), "mentioned": sum(item["mentioned"] for item in items),
               "own_source": sum(item["own_source"] for item in items), "surfaces": items}
              for day, items in sorted(by_date.items())]
    return rounds, missed


def build_client_plan(sb, client: dict) -> dict | None:
    if os.getenv("AI_PRESENCE_CLIENT_PLAN_ENABLED", "").strip().lower() != "true":
        return None
    slug = next((key for key in (client.get("client_id"), client.get("pixel_id")) if key in _pilot_plans()), None)
    if not slug:
        return None
    plan = _pilot_plans()[slug]
    cid = str(client["id"])
    vertical = client.get("vertical")
    own_host = (urlsplit(f"//{client.get('domain') or ''}").hostname or "").removeprefix("www.")
    prompts = _prompts(sb, cid)
    prompt_by_id = {str(prompt["id"]): prompt for prompt in prompts}
    by_id = defaultdict(list)
    for row in _metrics(sb, cid, start=plan["baseline_start"]):
        by_id[str(row["prompt_id"])].append(row)
    questions = []
    for item in plan["questions"]:
        matches = [str(p["id"]) for p in prompts if p.get("prompt_text") == item["question"]]
        pid = item.get("prompt_id") or (matches[0] if len(matches) == 1 else None)
        if not pid or pid not in prompt_by_id:
            continue
        question = redact_pii(item["question"])
        if vertical == "clinica" and not is_cfm_compliant(question):
            continue
        rounds, missed = _series(by_id[pid], own_host, _MENTION_NAMES[slug])
        rates = [r["mentioned"] / r["total"] for r in rounds]
        questions.append({**item, "prompt_id": pid, "question": question, "missed": missed, "rounds": rounds,
                          "mean": mean(rates) if rates else None,
                          "minimum": min(rates) if rates else None, "maximum": max(rates) if rates else None})

    memory = list_memory(sb, cid)
    allowed_ids = {question["prompt_id"] for question in questions}
    actions = []
    for action in plan["actions"]:
        if not set(action["prompt_ids"]) <= allowed_ids:
            continue
        rendered = json.dumps(action, ensure_ascii=False)
        if check_text_against_blocked_claims(rendered, memory):
            continue
        if vertical == "clinica" and not is_cfm_compliant(rendered):
            continue
        if slug == "enutri-4sph" and not is_anvisa_compliant(rendered):
            continue
        actions.append(action)
    return {"month": plan["month"], "questions": questions, "actions": actions}

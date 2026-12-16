"""Versioned, read-only AI Presence evidence for the internal OP-07 rule."""

import re
import unicodedata
from datetime import date
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID

from ...database import paginate_query
from ..ai_visibility_collector import redact_pii
from ..client_memory import list_memory
from .cfm import is_cfm_compliant
from .checks import classify_prompt_intent
from .source_map import _REFUSAL_MARKERS, clean_url, normalize_domain


def _normalized_words(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    plain = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(re.findall(r"[^\W_]+", plain))


def read_op07_evidence(
    sb,
    client_id: UUID,
    collection_date: date,
    *,
    clinical: bool,
    import_id: UUID | None = None,
    catalog_links: dict[UUID, dict[str, str]] | None = None,
) -> dict:
    """Use the worker service client with a canonical, pre-authorized client UUID."""
    cid = str(UUID(str(client_id)))
    day = collection_date.isoformat()

    def metrics_query():
        query = (sb.table("ai_visibility_metrics")
                 .select("id,import_id,prompt_id,platform,collection_location_code,cited_sources,response_text")
                 .eq("client_id", cid).eq("date", day).eq("own_brand_mentioned", False))
        return query.eq("import_id", str(import_id)) if import_id else query

    metrics = paginate_query(metrics_query)
    evidence = {"version": 1, "version_minor": 1, "client_id": cid, "collection_date": day, "observations": []}
    if not metrics:
        return evidence

    competitor_names = {
        _normalized_words(memory["text"])
        for memory in list_memory(sb, cid)
        if memory["type"] == "concorrente" and memory["scope"] == "account"
    } - {""}

    prompts = {str(p["id"]): p for p in paginate_query(
        lambda: sb.table("ai_visibility_prompts").select("id,prompt_text,category,intent,notes").eq("client_id", cid)
    )}
    brands = paginate_query(lambda: sb.table("ai_visibility_brands").select("id,brand_name,brand_aliases,website_url")
                            .eq("client_id", cid).eq("is_own_brand", True))
    if not brands:
        raise ValueError("OP-07 requires registered own-brand metadata")
    names = [name for brand in brands for name in [brand.get("brand_name"), *(brand.get("brand_aliases") or [])] if name]
    hosts = {normalize_domain(urlsplit(brand.get("website_url") or "").hostname or "") for brand in brands} - {""}
    names.extend(sorted(hosts))

    for row in metrics:
        prompt_id = str(row["prompt_id"])
        prompt = prompts.get(prompt_id)
        response = (row.get("response_text") or "").strip()
        if not prompt or not response or any(marker in response.lower() for marker in _REFUSAL_MARKERS):
            continue
        question = (prompt.get("prompt_text") or "").strip()
        if not question:
            continue
        category = (prompt.get("category") or "").strip().lower()
        intent = classify_prompt_intent(None, prompt.get("intent"), question, names)
        if category == "marca" or intent == "marca":
            continue
        if category in {"comparacao", "comparação"}:
            intent = "comparacao"
        elif (
            category in {"local", "local_procedimento"}
            or prompt.get("intent") == "local"
            or prompt.get("notes") == "norolabs_baseline:local"
        ):
            intent = "local"
        if clinical and (intent == "comparacao" or not is_cfm_compliant(question)):
            continue

        sources = {}
        for source in row.get("cited_sources") or []:
            url = source.get("url") if isinstance(source, dict) else source
            if not isinstance(url, str):
                continue
            host, cleaned = clean_url(url)
            if not cleaned:
                continue
            parsed = urlsplit(cleaned)
            if parsed.username or parsed.password:
                continue
            safe_url = urlunsplit(("https", parsed.netloc, parsed.path, "", ""))
            if redact_pii(safe_url) == safe_url:
                sources[safe_url] = host
        if any(host == own or host.endswith("." + own) for host in sources.values() for own in hosts):
            continue

        linked = (catalog_links or {}).get(UUID(prompt_id), {})
        normalized_response = ""
        if competitor_names:
            response_without_urls = re.sub(r"https?://[^\s<>)]+", " ", response, flags=re.IGNORECASE)
            normalized_response = f" {_normalized_words(response_without_urls)} "
        evidence["observations"].append({
            "observation_id": str(row["id"]),
            "collection_run_id": str(row["import_id"]) if row.get("import_id") else None,
            "prompt_id": prompt_id,
            "question": redact_pii(question),
            "intent": intent,
            "prompt_category": prompt.get("category"),
            "prompt_intent": prompt.get("intent"),
            "surface": row["platform"],
            "location_code": row.get("collection_location_code"),
            "sources": [{"domain": host, "url": url} for url, host in sources.items()],
            "competitor_mentions": sorted(
                name.replace(" ", "-") for name in competitor_names if f" {name} " in normalized_response
            ),
            "category_key": linked.get("category_key"),
            "product_key": linked.get("product_key"),
        })
    return evidence

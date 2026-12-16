"""AI Presence Source Map — aggregates cited domains/URLs in missed non-brand AI responses.

Reads ONLY already-collected DataForSEO responses stored in `ai_visibility_metrics`
and `ai_visibility_prompts` (zero external calls, zero writes, zero PII).

Classifies cited third-party domains by source type:
  1. `competitor_stores` — Lojas concorrentes
  2. `brands`            — Marcas (OEM / sites oficiais de marca)
  3. `marketplaces`      — Marketplaces
  4. `media_blogs`       — Mídia & Blogs (portais, listas, redes editoriais, YouTube)
  5. `forums`            — Fóruns & Comunidades (Reddit, Quora, Reclame Aqui, etc.)
  6. `institutional`     — Conselhos, associações e diretórios
  7. `other`             — Outras fontes
"""
from __future__ import annotations

import logging
import re
from typing import Any, Optional
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

logger = logging.getLogger(__name__)

SOURCE_CATEGORY_ORDER = (
    "competitor_stores",
    "brands",
    "marketplaces",
    "media_blogs",
    "forums",
    "institutional",
    "other",
)

SOURCE_CATEGORY_LABELS: dict[str, str] = {
    "competitor_stores": "Lojas concorrentes",
    "brands":            "Marcas",
    "marketplaces":      "Marketplaces",
    "media_blogs":       "Mídia & Blogs",
    "forums":            "Fóruns & Comunidades",
    "institutional":     "Conselhos, associações e diretórios",
    "other":             "Outras fontes",
}

PLATFORM_LABELS: dict[str, str] = {
    "chatgpt":    "ChatGPT",
    "gemini":     "Gemini",
    "ai_mode":    "Google AI Mode",
    "perplexity": "Perplexity",
}

QUESTION_TYPE_LABELS: dict[str, str] = {
    "categoria":  "Categoria",
    "comparacao": "Comparação",
}

_REFUSAL_MARKERS = (
    "verificações de segurança",
    "estão me impedindo de responder",
    "não consigo responder",
    "i cannot help with",
)

_IGNORED_HOSTS = frozenset({
    "google.com",
    "google.com.br",
    "images.openai.com",
    "googleusercontent.com",
    "vertexaisearch.cloud.google.com",
    "gstatic.com",
    "oaiusercontent.com",
    "chatgpt.com",
    "perplexity.ai",
})

_TRACKING_PARAMS = frozenset({
    "srsltid",
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_content",
    "utm_term",
    "fbclid",
    "gclid",
    "gbraid",
    "wbraid",
    "snrai_id",
    "ved",
    "sa",
})

_BRAND_DOMAINS = frozenset({
    "nestlenutre.com.br", "nestlehealthscience.com.br",
    "danonenutricia.com.br", "mundodanone.com.br",
    "fresenius-kabi.com", "fresubin.com",
    "nike.com.br", "nike.com",
    "newbalance.com.br", "newbalance.com", "newbalance.ua",
    "adidas.com.br", "adidas.com", "adidas.com.ar",
    "onitsukatiger.com",
    "asics.com.br", "asics.com",
    "salomon.com", "salomon.com.br",
    "puma.com", "puma.com.br",
    "vans.com.br", "vans.com",
    "converse.com.br", "converse.com",
    "mizuno.com.br", "mizuno.com",
    "reebok.com.br", "reebok.com",
    "hoka.com", "on-running.com", "underarmour.com.br",
    "autry-usa.com",
    "aloyoga.com", "lululemon.com",
})

_MARKETPLACE_DOMAINS = frozenset({
    "droper.app",
    "centauro.com.br",
    "netshoes.com.br",
    "dafiti.com.br",
    "mercadolivre.com.br",
    "amazon.com.br", "amazon.com",
    "magazineluiza.com.br",
    "shopee.com.br",
    "farfetch.com",
    "enjoei.com.br",
    "etsy.com",
    "elo7.com.br",
    "creema.jp",
    "stockx.com",
    "goat.com",
    "novelship.com",
    "kickscrew.com",
    "flightclub.com",
    "stadiumgoods.com",
    "buyma.com",
    "claroshop.com",
    "falabella.com",
    "croket.co.kr",
    "web.croket.co.kr",
})

_FORUM_DOMAINS = frozenset({
    "reddit.com",
    "quora.com",
    "reclameaqui.com.br",
    "hardmob.com.br",
    "adrenaline.com.br",
    "pelando.com.br",
    "promobit.com.br",
    "disqus.com",
    "jusbrasil.com.br",
})

_MEDIA_BLOG_DOMAINS = frozenset({
    "90sneakers.com",
    "cupomonline.com.br",
    "manualdohomemmoderno.com.br",
    "gazetadepinheiros.com.br",
    "rankingdesites.com.br",
    "contracoutura.pt",
    "descontostop.com",
    "youtube.com", "youtu.be",
    "instagram.com",
    "tiktok.com",
    "linkedin.com", "pt.linkedin.com",
    "thesolesupplier.co.uk",
    "nicekicks.com",
    "parkshopping.com.br",
    "gq.globo.com", "globo.com",
    "ig.com.br", "gente.ig.com.br",
    "bahianoticias.com.br",
    "melhorcomprar.com.br",
    "abest.com.br",
    "sneakersbr.co",
    "snkcult.com.br",
    "my-best.com", "br.my-best.com",
    "siteconfiavel.com.br",
    "ehconfiavel.com.br",
    "ondeimportar.com.br",
    "revenuebase.ai",
    "mwm.ai",
    "mundodeportivo.com",
    "sneaktorious.com",
    "nashein.com",
    "wear.jp",
    "wikipedia.org", "pt.wikipedia.org",
})

# Confirmed e-commerce stores (prevents `/blog/` URL heuristics from flipping a store into `media_blogs`)
_KNOWN_STORE_DOMAINS = frozenset({
    "drogasil.com.br", "drogaraia.com.br", "nutricaototal.com.br",
    "nutrine.com.br", "hnutri.com.br", "humanaalimentar.com.br",
    "nanacare.com.br", "nutriport.com.br", "lojanutriexpress.com.br",
    "palmtree48.com.br",
    "juicysneakers.com.br",
    "artwalk.com.br",
    "maze.com.br",
    "sneakersnew.com.br",
    "gdlp.com.br",
    "guadalupestore.com.br",
    "lojavirus.com.br",
    "youridstore.com.br",
    "thehypestore.com.br",
    "sunika.com.br",
    "authenticfeet.com.br",
    "thegamecollective.com.br",
    "wtennis.com.br",
    "b2online.com.br",
    "endclothing.com",
    "dtlr.com",
    "8and9.com",
    "sivasdescalzo.com",
    "korossy.com.br",
    "shopdoscristais.com.br",
    "usealmabrasileira.com.br",
})

_DOMAIN_DISPLAY_NAMES: dict[str, str] = {
    "lista.mercadolivre.com.br": "Mercado Livre",
    "mercadolivre.com.br": "Mercado Livre",
    "drogasil.com.br": "Drogasil",
    "drogaraia.com.br": "Droga Raia",
    "nutricaototal.com.br": "Nutrição Total",
    "nutrine.com.br": "Nutrine",
    "hnutri.com.br": "HNutri",
    "nestlenutre.com.br": "Nestlé Nutre",
    "nestlehealthscience.com.br": "Nestlé Health Science",
    "danonenutricia.com.br": "Danone Nutricia",
    "mundodanone.com.br": "Mundo Danone",
    "fresenius-kabi.com": "Fresenius Kabi",
    "fresubin.com": "Fresubin",
    "artwalk.com.br": "Artwalk",
    "gdlp.com.br": "Guadalupe Store",
    "guadalupestore.com.br": "Guadalupe Store",
    "maze.com.br": "Maze",
    "lojavirus.com.br": "Loja Virus",
    "sunika.com.br": "Sunika",
    "youridstore.com.br": "Your ID",
    "thehypestore.com.br": "The Hype Store",
    "wtennis.com.br": "World Tennis",
    "b2online.com.br": "B2 Online",
    "palmtree48.com.br": "Palm Tree 48",
    "juicysneakers.com.br": "Juicy Sneakers",
    "sneakersnew.com.br": "Sneakers New",
    "authenticfeet.com.br": "Authentic Feet",
    "korossy.com.br": "Korossy",
    "shopdoscristais.com.br": "Shop dos Cristais",
    "usealmabrasileira.com.br": "Alma Brasileira",
    "droper.app": "Droper",
    "centauro.com.br": "Centauro",
    "netshoes.com.br": "Netshoes",
    "dafiti.com.br": "Dafiti",
    "novelship.com": "Novelship",
    "kickscrew.com": "KicksCrew",
    "nike.com.br": "Nike",
    "nike.com": "Nike",
    "newbalance.com.br": "New Balance",
    "newbalance.com": "New Balance",
    "adidas.com.br": "Adidas",
    "adidas.com": "Adidas",
    "onitsukatiger.com": "Onitsuka Tiger",
    "asics.com.br": "Asics",
    "salomon.com": "Salomon",
    "autry-usa.com": "Autry",
    "90sneakers.com": "90 Sneakers",
    "cupomonline.com.br": "Cupom Online",
    "manualdohomemmoderno.com.br": "Manual do Homem Moderno",
    "gazetadepinheiros.com.br": "Gazeta de Pinheiros",
    "rankingdesites.com.br": "Ranking de Sites",
    "contracoutura.pt": "Contracoutura",
    "descontostop.com": "Descontos Top",
    "youtube.com": "YouTube",
    "instagram.com": "Instagram",
    "tiktok.com": "TikTok",
    "linkedin.com": "LinkedIn",
    "reddit.com": "Reddit",
    "reclameaqui.com.br": "Reclame Aqui",
    "endclothing.com": "END. Clothing",
    "dtlr.com": "DTLR",
    "thesolesupplier.co.uk": "The Sole Supplier",
    "nicekicks.com": "Nice Kicks",
    "thegamecollective.com.br": "The Game Collective",
    "sothebys.com": "Sotheby's",
}

_URL_IN_TEXT_RE = re.compile(r"https?://[^\s\)\]>\"']+")
_BLOG_PATH_HINTS = ("/blog/", "/blogs/", "/noticia/", "/noticias/", "/dicas/", "/artigo/", "/news/", "/post/", "/review/")
_FORUM_PATH_HINTS = ("/r/", "/forum", "/forums/", "/community/", "/thread/")


def normalize_domain(raw_host: str) -> str:
    host = (raw_host or "").strip().lower().split(":")[0]
    if host.startswith("www."):
        host = host[4:]
    if host.startswith("m."):
        host = host[2:]
    if host.startswith("pt.") and host.endswith("linkedin.com"):
        host = "linkedin.com"
    if host.startswith("br.") and host.endswith("my-best.com"):
        host = "my-best.com"
    return host


def clean_url(raw_url: str) -> tuple[str, str]:
    """Return `(normalized_domain, clean_url_without_tracking)` or `('', '')` if invalid/ignored."""
    s = (raw_url or "").strip().rstrip(".,;:")
    if not s or not s.lower().startswith(("http://", "https://")):
        return "", ""
    try:
        parsed = urlparse(s)
    except Exception:
        return "", ""
    dom = normalize_domain(parsed.netloc)
    if not dom or "." not in dom:
        return "", ""
    if dom in _IGNORED_HOSTS or any(dom.endswith("." + ig) for ig in _IGNORED_HOSTS):
        return "", ""

    clean_qs = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in _TRACKING_PARAMS and not k.lower().startswith("utm_")
    ]
    rebuilt = urlunparse((
        "https",
        parsed.netloc.lower(),
        parsed.path or "/",
        "",
        urlencode(clean_qs),
        "",
    ))
    return dom, rebuilt


def classify_source_domain(domain: str, sample_urls: Optional[list[str]] = None) -> str:
    """Classify a cited domain without treating unknown sites as competing stores."""
    dom = normalize_domain(domain)
    institutional = ("cfm.org.br", "cremesp.org.br", "cirurgiaplastica.org.br", "doctoralia.com.br")
    if any(dom == host or dom.endswith("." + host) for host in institutional):
        return "institutional"
    if dom in _FORUM_DOMAINS or any(dom.endswith("." + d) for d in _FORUM_DOMAINS):
        return "forums"
    if dom in _MARKETPLACE_DOMAINS or any(dom.endswith("." + d) for d in _MARKETPLACE_DOMAINS):
        return "marketplaces"
    if dom in _BRAND_DOMAINS or any(dom.endswith("." + d) for d in _BRAND_DOMAINS):
        return "brands"
    if dom in _MEDIA_BLOG_DOMAINS or any(dom.endswith("." + d) for d in _MEDIA_BLOG_DOMAINS):
        return "media_blogs"
    if dom in _KNOWN_STORE_DOMAINS or any(dom.endswith("." + d) for d in _KNOWN_STORE_DOMAINS):
        return "competitor_stores"

    # Path heuristics for unclassified domains
    paths = [urlparse(u).path.lower() for u in (sample_urls or []) if u]
    if any(any(h in p for h in _FORUM_PATH_HINTS) for p in paths):
        return "forums"
    if paths and all(any(h in p for h in _BLOG_PATH_HINTS) for p in paths):
        return "media_blogs"
    if any(tok in dom for tok in ("blog", "news", "revista", "portal", "gazeta", "guia", "ranking", "cupom", "desconto")):
        return "media_blogs"
    return "other"


def friendly_domain_name(domain: str) -> str:
    dom = normalize_domain(domain)
    if dom in _DOMAIN_DISPLAY_NAMES:
        return _DOMAIN_DISPLAY_NAMES[dom]
    base = dom.split(".")[0]
    return base.replace("-", " ").replace("_", " ").title() if base else dom


def _extract_urls_from_row(row: dict) -> list[tuple[str, str]]:
    """Extract clean `(domain, url)` pairs from `cited_sources` (or fallback `response_text`)."""
    raw_urls: list[str] = []
    cited = row.get("cited_sources")
    if isinstance(cited, list):
        for entry in cited:
            if isinstance(entry, dict) and entry.get("url"):
                raw_urls.append(str(entry["url"]))
            elif isinstance(entry, str):
                raw_urls.append(entry)

    if not raw_urls and row.get("response_text"):
        raw_urls.extend(_URL_IN_TEXT_RE.findall(str(row["response_text"])))

    seen_urls: set[str] = set()
    cleaned: list[tuple[str, str]] = []
    for u in raw_urls:
        dom, cu = clean_url(u)
        if not dom or not cu or cu in seen_urls:
            continue
        seen_urls.add(cu)
        cleaned.append((dom, cu))
    return cleaned


def build_missed_source_map_from_rows(
    metrics_rows: list[dict],
    prompts_by_id: dict[str, dict],
    *,
    client_domain: Optional[str] = None,
    vertical: str = "ecommerce",
    collection_date: Optional[str] = None,
) -> dict[str, Any]:
    """Pure builder for the AI Presence Source Map (ideal for unit testing & live API)."""
    own_dom = normalize_domain(client_domain or "")
    is_clinic = vertical == "clinica"

    domain_agg: dict[str, dict[str, Any]] = {}
    by_question: list[dict[str, Any]] = []
    missed_total = 0
    refused_count = 0
    missed_with_sources = 0
    missed_without_sources = 0
    total_url_citations = 0

    for row in metrics_rows:
        if row.get("own_brand_mentioned") is not False:
            continue
        p = prompts_by_id.get(row.get("prompt_id") or "") or {}
        prompt_text = (p.get("prompt_text") or row.get("prompt_text") or "").strip()
        q_type = (p.get("category") or row.get("question_type") or "").strip().lower() or "categoria"

        # Non-brand only
        if q_type == "marca":
            continue
        # CFM rule: clinics omit promotional comparisons
        if is_clinic and q_type == "comparacao":
            continue

        raw_text = (row.get("response_text") or "").strip().lower()
        if raw_text and any(marker in raw_text for marker in _REFUSAL_MARKERS):
            refused_count += 1
            continue

        missed_total += 1
        platform = (row.get("platform") or "").strip().lower() or "unknown"
        extracted = [
            (dom, u)
            for dom, u in _extract_urls_from_row(row)
            if not (own_dom and (dom == own_dom or dom.endswith("." + own_dom)))
        ]

        if extracted:
            missed_with_sources += 1
        else:
            missed_without_sources += 1

        # Deduplicate domains within a single response for `responses_cited`
        urls_by_dom_in_resp: dict[str, list[str]] = {}
        for dom, u in extracted:
            urls_by_dom_in_resp.setdefault(dom, []).append(u)
            total_url_citations += 1

        question_domains: list[dict[str, Any]] = []
        for dom, urls in urls_by_dom_in_resp.items():
            agg = domain_agg.setdefault(
                dom,
                {
                    "domain": dom,
                    "display_name": friendly_domain_name(dom),
                    "responses_cited": 0,
                    "url_citations": 0,
                    "platforms": set(),
                    "question_types": set(),
                    "sample_urls": [],
                    "prompts": [],
                },
            )
            agg["responses_cited"] += 1
            agg["url_citations"] += len(urls)
            agg["platforms"].add(platform)
            agg["question_types"].add(q_type)
            for u in urls:
                if u not in agg["sample_urls"] and len(agg["sample_urls"]) < 3:
                    agg["sample_urls"].append(u)
            if prompt_text and prompt_text not in agg["prompts"]:
                agg["prompts"].append(prompt_text)

            cat_key = classify_source_domain(dom, urls)
            question_domains.append({
                "domain": dom,
                "display_name": friendly_domain_name(dom),
                "category": cat_key,
                "category_label": SOURCE_CATEGORY_LABELS[cat_key],
                "urls": urls[:3],
            })

        by_question.append({
            "prompt": prompt_text,
            "question_type": q_type,
            "question_type_label": QUESTION_TYPE_LABELS.get(q_type, q_type.title()),
            "platform": platform,
            "platform_label": PLATFORM_LABELS.get(platform, platform.title()),
            "has_sources": bool(question_domains),
            "cited_domains_count": len(question_domains),
            "cited_domains": question_domains,
        })

    # Finalize domain list + category breakdown
    domains_out: list[dict[str, Any]] = []
    by_category: dict[str, dict[str, Any]] = {
        cat: {
            "key": cat,
            "label": SOURCE_CATEGORY_LABELS[cat],
            "unique_domains": 0,
            "responses_cited": 0,
            "url_citations": 0,
        }
        for cat in SOURCE_CATEGORY_ORDER
    }

    for dom, agg in domain_agg.items():
        cat = classify_source_domain(dom, agg["sample_urls"])
        plats = sorted(agg["platforms"])
        qtypes = sorted(agg["question_types"])
        entry = {
            "domain": dom,
            "display_name": agg["display_name"],
            "category": cat,
            "category_label": SOURCE_CATEGORY_LABELS[cat],
            "responses_cited": agg["responses_cited"],
            "url_citations": agg["url_citations"],
            "platforms": plats,
            "platform_labels": [PLATFORM_LABELS.get(p, p.title()) for p in plats],
            "question_types": qtypes,
            "question_type_labels": [QUESTION_TYPE_LABELS.get(q, q.title()) for q in qtypes],
            "sample_urls": agg["sample_urls"],
            "prompts": agg["prompts"],
        }
        domains_out.append(entry)
        by_category[cat]["unique_domains"] += 1
        by_category[cat]["responses_cited"] += agg["responses_cited"]
        by_category[cat]["url_citations"] += agg["url_citations"]

    domains_out.sort(key=lambda d: (-d["responses_cited"], -d["url_citations"], d["domain"]))
    by_question.sort(key=lambda q: (0 if q["has_sources"] else 1, q["question_type"], q["prompt"], q["platform"]))

    return {
        "available": missed_total > 0,
        "collection_date": collection_date,
        "summary": {
            "missed_non_brand_total": missed_total,
            "refused_count": refused_count,
            "missed_with_sources": missed_with_sources,
            "missed_without_sources": missed_without_sources,
            "unique_domains": len(domains_out),
            "total_url_citations": total_url_citations,
        },
        "by_category": [by_category[cat] for cat in SOURCE_CATEGORY_ORDER],
        "domains": domains_out,
        "by_question": by_question,
    }


def build_missed_source_map(
    sb,
    client_id: str,
    *,
    client_domain: Optional[str] = None,
    vertical: str = "ecommerce",
) -> dict[str, Any]:
    """Load latest DataForSEO `ai_visibility_metrics` for a client and build the Source Map."""
    try:
        latest_rows = (
            sb.table("ai_visibility_metrics")
            .select("date")
            .eq("client_id", client_id)
            .order("date", desc=True)
            .limit(1)
            .execute()
        ).data or []
        if not latest_rows or not latest_rows[0].get("date"):
            return build_missed_source_map_from_rows(
                [], {}, client_domain=client_domain, vertical=vertical, collection_date=None
            )
        latest_date = str(latest_rows[0]["date"])

        metrics_rows = (
            sb.table("ai_visibility_metrics")
            .select("id,prompt_id,date,platform,own_brand_mentioned,cited_sources,response_text")
            .eq("client_id", client_id)
            .eq("date", latest_date)
            .eq("own_brand_mentioned", False)
            .execute()
        ).data or []

        prompt_rows = (
            sb.table("ai_visibility_prompts")
            .select("id,prompt_text,category,intent")
            .eq("client_id", client_id)
            .execute()
        ).data or []
        prompts_by_id = {p["id"]: p for p in prompt_rows}

        return build_missed_source_map_from_rows(
            metrics_rows,
            prompts_by_id,
            client_domain=client_domain,
            vertical=vertical,
            collection_date=latest_date,
        )
    except Exception as exc:
        logger.warning("source_map: failed for client %s: %s", client_id, exc)
        return build_missed_source_map_from_rows(
            [], {}, client_domain=client_domain, vertical=vertical, collection_date=None
        )

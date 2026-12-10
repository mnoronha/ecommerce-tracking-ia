"""Run the nine Phase 0 checks using read-only sources."""
import argparse
import csv
import json
import logging
import os
import re
import sys
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "apps" / "api"))

import httpx
from app.database import get_supabase
from app.services import crypto, ga4_reporting, merchant_center, robots_validator, schema_auditor

PILOTS = {"lk-sneakers": False, "dipua": False, "clinica-tarcio-caetano": True}
CHECKS = (
    ("geo.appearance", "NOROLABS_SEO", "HIGH"),
    ("feed.disapprovals", "NOROLABS_MEDIA", "HIGH"),
    ("feed.attributes", "ECOMMERCE_PLATFORM", "HIGH"),
    ("schema.product", "DEVELOPER", "HIGH"),
    ("schema.local", "DEVELOPER", "HIGH"),
    ("access.robots", "DEVELOPER", "HIGH"),
    ("local.gbp_complete", "CLIENT", "HIGH"),
    ("rep.reviews", "CLIENT", "MEDIUM"),
    ("track.ai_sources", "NOROLABS_TRACKING", "MEDIUM"),
)
NA = ("NOT_APPLICABLE", "Check fora da vertical.")


def guard(check):
    try:
        return check()
    except Exception as exc:
        status = getattr(exc, "code", None)
        denied = str(status) in {"401", "403", "42501", "PGRST301"}
        return ("UNKNOWN" if denied else "ERROR", f"Fonte indisponível ({type(exc).__name__}).")


def domain_for(client, override):
    for candidate in (
        override,
        client.get("search_console_site_url"),
        client.get("shopify_store_domain"),
        client.get("shopify_domain"),
    ):
        if candidate:
            host = urlsplit("//" + candidate.removeprefix("sc-domain:") if "://" not in candidate else candidate).hostname
            if host:
                return host
    return None


def robots(domain):
    if not domain:
        return "UNKNOWN", "Domínio público indisponível."
    result = robots_validator.validate_robots_txt(domain)
    error = result.get("fetch_error")
    if error:
        if error in {"HTTP 401", "HTTP 403", "HTTP 429"}:
            return "UNKNOWN", "Acesso ao robots.txt indisponível."
        if error in {"HTTP 404", "HTTP 410"}:
            return "WARN", "robots.txt ausente no domínio."
        return "ERROR", "Falha técnica ao consultar robots.txt."
    blocked = [bot["name"] for bot in result["bots"] if bot["blocked"]]
    return ("FAIL", f"Bloqueios detectados: {', '.join(blocked)}.") if blocked else ("PASS", "Sem bloqueio total detectado no robots.txt.")


def schema(domain, clinic):
    if not domain:
        return "UNKNOWN", "Domínio público indisponível."
    home = f"https://{domain}"
    if clinic:
        html = schema_auditor._fetch_page(home)
        if html is None:
            return "UNKNOWN", "Página inicial indisponível."
        documents = schema_auditor._extract_schemas(html)
        nodes = [node for document in documents for node in [document, *document.get("@graph", [])] if isinstance(node, dict)]
        typed = [node for node in nodes if schema_auditor._schema_types([{k: v for k, v in node.items() if k != "@graph"}]) & {"LocalBusiness", "MedicalBusiness", "MedicalClinic", "Physician", "Dentist"}]
        if not typed:
            return "FAIL", "Página inicial sem JSON-LD de negócio local ou clínica."
        if not any(node.get("name") and node.get("address") for node in typed):
            return "WARN", "JSON-LD local presente, porém sem nome e endereço completos."
        return "PASS", "JSON-LD local com nome e endereço na página inicial."

    from xml.etree import ElementTree
    pending = [home + "/sitemap.xml"]
    visited = set()
    products = []
    while pending and len(visited) < 12 and len(products) < 3:
        url = pending.pop(0)
        if url in visited:
            continue
        visited.add(url)
        response = httpx.get(url, timeout=12, follow_redirects=True)
        if response.status_code != 200:
            continue
        tree = ElementTree.fromstring(response.content)
        for loc in tree.findall(".//{*}loc"):
            value = (loc.text or "").strip()
            parsed = urlsplit(value)
            if parsed.scheme != "https" or parsed.hostname != domain:
                continue
            if tree.tag.endswith("sitemapindex"):
                pending.append(value)
            elif any(part in parsed.path for part in ("/products/", "/produto/", "/produtos/", "/product/")) or parsed.path.endswith("/p"):
                products.append(value)
    sampled = valid = 0
    for url in dict.fromkeys(products):
        if sampled >= 3:
            break
        html = schema_auditor._fetch_page(url)
        if html is None:
            continue
        sampled += 1
        documents = schema_auditor._extract_schemas(html)
        nodes = [node for document in documents for node in [document, *document.get("@graph", [])] if isinstance(node, dict)]
        for node in nodes:
            kind = node.get("@type")
            if kind != "Product" and not (isinstance(kind, list) and "Product" in kind):
                continue
            offers = node.get("offers", [])
            offers = offers if isinstance(offers, list) else [offers]
            if not schema_auditor._check_product_schema([{**node, "@type": "Product"}]) and any(
                isinstance(offer, dict) and offer.get("@type") in ("Offer", "AggregateOffer")
                and offer.get("priceCurrency") and (offer.get("price") is not None or offer.get("lowPrice") is not None)
                for offer in offers
            ):
                valid += 1
                break
    if not sampled:
        return "UNKNOWN", "Nenhuma página de produto verificável na amostra do sitemap."
    return ("PASS" if valid == sampled else "WARN" if valid else "FAIL",
            f"{valid}/{sampled} páginas com Product e Offer válidos na amostra.")


def feed(client, today, attributes):
    if not client.get("merchant_center_id"):
        return "UNKNOWN", "Merchant Center sem conta configurada."
    snapshot = merchant_center.get_latest_snapshot(client["id"])
    if not snapshot:
        return "UNKNOWN", "Sem snapshot do Merchant Center."
    day = snapshot["snapshot_date"]
    if date.fromisoformat(day) < today - timedelta(days=7):
        return "UNKNOWN", f"Último snapshot em {day}, fora da janela de sete dias."
    if attributes:
        rows = (get_supabase().table("merchant_products").select("gtin,brand,raw_data")
                .eq("client_id", client["id"]).eq("snapshot_date", day).order("product_id").limit(100).execute().data)
        if not rows:
            return "UNKNOWN", "Sem produtos no snapshot."
        counts = {field: sum(not (row.get(field) or (row.get("raw_data") or {}).get(field)) for row in rows)
                  for field in ("gtin", "brand", "color", "size", "material")}
        return ("WARN" if any(counts.values()) else "PASS",
                f"Amostra de {len(rows)} produtos. Ausentes: " + ", ".join(f"{k}={v}" for k, v in counts.items()) +
                ". Aplicabilidade por categoria requer revisão.")
    rejected = snapshot.get("disapproved_products")
    with_errors = snapshot.get("products_with_errors")
    if rejected is None or with_errors is None:
        return "UNKNOWN", f"Snapshot {day} sem contagens completas de reprovações e erros."
    return ("FAIL" if rejected or with_errors else "PASS",
            f"Snapshot {day}. Produtos reprovados: {rejected}. Produtos com erros: {with_errors}.")


def ga4(client, today):
    raw_token, prop = client.get("google_ads_refresh_token"), client.get("ga4_property_id")
    token = crypto.decrypt_secret(raw_token) if raw_token else None
    if not token or not prop:
        return "UNKNOWN", "Propriedade GA4 ou conexão Google indisponível."
    result = ga4_reporting.fetch_ai_traffic(prop, token, today - timedelta(days=28), today - timedelta(days=1))
    if error := result.get("error"):
        status = "UNKNOWN" if error in {"token_refresh_failed", "GA4 HTTP 401", "GA4 HTTP 403", "GA4 HTTP 404"} else "ERROR"
        return status, "Consulta ao GA4 indisponível."
    sessions = result["summary"]["sessions"]
    return ("PASS" if sessions else "WARN",
            f"GA4 respondeu para 28 dias completos. Sessões de IA registradas: {sessions}.")



def gbp(slug, today, reviews):
    prefix = "PRESENCE_GBP_" + slug.upper().replace("-", "_")
    location = os.getenv(prefix + "_LOCATION")
    access_token = os.getenv(prefix + "_TOKEN")
    if not location or not access_token:
        return "UNKNOWN", "Sem integração autorizada com o Perfil da Empresa."
    match = re.fullmatch(r"accounts/([0-9]+)/locations/([0-9]+)", location)
    if not match:
        return "ERROR", "Referência de localização do Perfil da Empresa inválida."
    if reviews:
        url = f"https://mybusiness.googleapis.com/v4/{location}/reviews"
        params = {"orderBy": "updateTime desc", "pageSize": 1,
                  "fields": "averageRating,totalReviewCount,reviews(createTime,updateTime)"}
    else:
        url = f"https://mybusinessbusinessinformation.googleapis.com/v1/locations/{match[2]}"
        params = {"readMask": "title,categories,phoneNumbers,websiteUri,regularHours,storefrontAddress"}
    response = httpx.get(url, params=params, timeout=15, headers={"Authorization": f"Bearer {access_token}"})
    if response.status_code in {401, 403, 404}:
        return "UNKNOWN", "Conta sem acesso à localização do Perfil da Empresa."
    response.raise_for_status()
    result = response.json()
    if not reviews:
        missing = [key for key in ("title", "categories", "phoneNumbers", "websiteUri", "regularHours", "storefrontAddress")
                   if not result.get(key)]
        return ("WARN", "Campos ausentes: " + ", ".join(missing)) if missing else ("PASS", "Seis campos de perfil preenchidos.")
    if "totalReviewCount" not in result:
        return "UNKNOWN", "A API não retornou contagem de avaliações."
    count = result["totalReviewCount"]
    rating = result.get("averageRating")
    latest = (result.get("reviews") or [{}])[0].get("updateTime")
    recent = bool(latest and date.fromisoformat(latest[:10]) >= today - timedelta(days=90))
    return ("PASS" if count and recent else "WARN",
            f"Avaliações: {count}. Nota média: {rating if rating is not None else 'indisponível'}. Atualização mais recente: {latest[:10] if latest else 'indisponível'}.")


def appearance(slug, geo_file):
    if slug != "lk-sneakers" or not geo_file:
        return "UNKNOWN", "Sem coleta GEO válida para este piloto."
    rows = json.loads(geo_file.read_text(encoding="utf-8"))["calls"]
    valid = [row for row in rows if isinstance(row.get("appearance"), bool)]
    if not valid:
        return "UNKNOWN", "Coleta GEO sem resposta válida."
    seen = sum(row["appearance"] for row in valid)
    status = "PASS" if seen == len(valid) else "WARN" if seen else "FAIL"
    return status, f"{seen}/{len(valid)} aparições verificadas em {len(rows)} chamadas. Amostra inicial."


def audit(slug, clinic, today, domain_override, geo_file):
    client = {}
    try:
        client = (get_supabase().table("clients")
                  .select("id,shopify_domain,shopify_store_domain,search_console_site_url,merchant_center_id,ga4_property_id,google_ads_refresh_token")
                  .eq("client_id", slug).eq("is_active", True).limit(1).execute().data or [{}])[0]
    except Exception:
        pass
    domain = domain_for(client, domain_override)
    functions = (
        lambda: appearance(slug, geo_file),
        lambda: NA if clinic else feed(client, today, False),
        lambda: NA if clinic else feed(client, today, True),
        lambda: NA if clinic else schema(domain, False),
        lambda: schema(domain, True) if clinic else NA,
        lambda: robots(domain),
        lambda: gbp(slug, today, False) if clinic else NA,
        lambda: gbp(slug, today, True),
        lambda: ga4(client, today),
    )
    for (check, owner, severity), run in zip(CHECKS, functions, strict=True):
        status, evidence = guard(run)
        yield check, status, evidence, severity if status in {"FAIL", "WARN"} else "", owner


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--date", type=date.fromisoformat, default=date.today())
    parser.add_argument("--domain", action="append", default=[], metavar="PILOTO=DOMÍNIO")
    parser.add_argument("--lk-geo", type=Path)
    args = parser.parse_args()
    domains = dict(entry.split("=", 1) for entry in args.domain)
    logging.disable(logging.CRITICAL)
    args.output.mkdir(parents=True, exist_ok=True)
    for slug, clinic in PILOTS.items():
        with (args.output / f"{slug}.csv").open("w", newline="", encoding="utf-8") as output:
            writer = csv.writer(output)
            writer.writerow(("check", "status", "evidencia", "severidade", "responsavel"))
            writer.writerows(audit(slug, clinic, args.date, domains.get(slug), args.lk_geo))


if __name__ == "__main__":
    main()

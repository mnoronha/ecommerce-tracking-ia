"""Individual AI Presence checks (9 Phase 0 checks + LK quick wins + CWV + GSC health)."""

from __future__ import annotations

import logging
import os
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional
from urllib.parse import urlsplit
from xml.etree import ElementTree

import httpx

from .. import core_web_vitals, crypto, ga4_reporting, merchant_center, robots_validator, schema_auditor
from .models import CHECK_CATALOG, CheckResult, FindingSpec

logger = logging.getLogger(__name__)

_PRODUCT_BATCH_SIZE = 1000
_PRODUCT_MAX_ROWS = 25000
_CWV_LCP_GOOD_MS = 2500.0
_CWV_LCP_POOR_MS = 4000.0


def _make_result(
    check_id: str,
    status: str,
    *,
    confidence: Optional[str] = None,
    sample_coverage: Optional[float] = None,
    evidence: Optional[dict[str, Any]] = None,
    findings: Optional[list[FindingSpec]] = None,
) -> CheckResult:
    area, weight = CHECK_CATALOG[check_id]
    return CheckResult(
        check_id=check_id,
        area=area,
        status=status,
        weight=weight,
        confidence=confidence,
        sample_coverage=sample_coverage,
        evidence_snapshot=evidence or {},
        findings=findings or [],
    )


def _na(check_id: str, reason: str = "Check fora da vertical do cliente.") -> CheckResult:
    return _make_result(check_id, "NOT_APPLICABLE", evidence={"reason": reason})


def _unknown(check_id: str, reason: str, extra: Optional[dict[str, Any]] = None) -> CheckResult:
    ev = {"reason": reason}
    if extra:
        ev.update(extra)
    return _make_result(check_id, "UNKNOWN", confidence="LOW", evidence=ev)


def load_merchant_product_stats(sb, client_id: str, snapshot_date: str) -> dict[str, Any]:
    """
    Lightweight paginated scan over `merchant_products` for one snapshot_date
    (selecting only structured columns — never the raw_data JSONB blob).
    """
    total = 0
    missing_gtin = 0
    missing_brand = 0
    with_custom_label = 0
    offset = 0

    while offset < _PRODUCT_MAX_ROWS:
        rows = (
            sb.table("merchant_products")
            .select("gtin,brand,custom_label_0,custom_label_1,custom_label_2")
            .eq("client_id", client_id)
            .eq("snapshot_date", snapshot_date)
            .order("product_id")
            .range(offset, offset + _PRODUCT_BATCH_SIZE - 1)
            .execute()
        ).data or []
        if not rows:
            break
        for row in rows:
            total += 1
            if not (row.get("gtin") or "").strip():
                missing_gtin += 1
            if not (row.get("brand") or "").strip():
                missing_brand += 1
            if any(
                (row.get(k) or "").strip()
                for k in ("custom_label_0", "custom_label_1", "custom_label_2")
            ):
                with_custom_label += 1
        if len(rows) < _PRODUCT_BATCH_SIZE:
            break
        offset += _PRODUCT_BATCH_SIZE

    return {
        "sampled": total,
        "missing_gtin": missing_gtin,
        "missing_brand": missing_brand,
        "with_custom_label": with_custom_label,
    }


# ── 1. geo.appearance (AI Visibility) ─────────────────────────────────────────

def check_geo_appearance(sb, client: dict, vertical: str, today: date) -> CheckResult:
    cutoff = (today - timedelta(days=30)).isoformat()
    rows = (
        sb.table("ai_visibility_metrics")
        .select("platform,own_brand_mentioned,date")
        .eq("client_id", client["id"])
        .gte("date", cutoff)
        .execute()
    ).data or []

    valid = [r for r in rows if r.get("own_brand_mentioned") is not None]
    if not valid:
        return _unknown(
            "geo.appearance",
            "Sem coleta DataForSEO / AI Visibility nos últimos 30 dias.",
            {"window_days": 30, "rows_found": 0},
        )

    total = len(valid)
    mentioned = sum(1 for r in valid if r.get("own_brand_mentioned") is True)
    rate = round(mentioned / total, 4)

    by_platform: dict[str, dict[str, int]] = {}
    for r in valid:
        plat = r.get("platform") or "unknown"
        bucket = by_platform.setdefault(plat, {"total": 0, "mentioned": 0})
        bucket["total"] += 1
        if r.get("own_brand_mentioned") is True:
            bucket["mentioned"] += 1

    if rate >= 0.50:
        status = "PASS"
    elif rate > 0.0:
        status = "WARN"
    else:
        status = "FAIL"

    confidence = "HIGH" if total >= 20 else ("MEDIUM" if total >= 8 else "LOW")
    evidence = {
        "window_days": 30,
        "valid_responses": total,
        "mentioned_count": mentioned,
        "appearance_rate": rate,
        "by_platform": by_platform,
    }

    findings: list[FindingSpec] = []
    if status in ("FAIL", "WARN"):
        pct = round(rate * 100.0, 1)
        severity = "HIGH" if rate < 0.25 else "MEDIUM"
        if vertical == "clinica":
            summary = (
                f"Presença da clínica em respostas de IA em {pct}% "
                f"({mentioned}/{total} consultas nos últimos 30 dias)."
            )
            recommendation = (
                "Estruturar conteúdo informativo e educativo sobre especialidades, "
                "procedimentos e localização nos Jardins (São Paulo), sujeito à "
                "revisão regulatória do CFM antes da publicação."
            )
        else:
            summary = (
                f"Taxa de aparição da marca em respostas de IA em {pct}% "
                f"({mentioned}/{total} consultas nos últimos 30 dias)."
            )
            recommendation = (
                "Fortalecer páginas citáveis de categoria/produto, dados estruturados "
                "e menções externas confiáveis para ampliar a presença em ChatGPT, "
                "Gemini, AI Mode e Perplexity."
            )
        findings.append(
            FindingSpec(
                check_id="geo.appearance",
                entity="rate",
                severity=severity,
                owner="NOROLABS_SEO",
                summary=summary,
                recommendation=recommendation,
                evidence={"check_id": "geo.appearance", **evidence},
                confidence=confidence,
                regulatory_review=(vertical == "clinica"),
            )
        )

    return _make_result(
        "geo.appearance",
        status,
        confidence=confidence,
        sample_coverage=1.0,
        evidence=evidence,
        findings=findings,
    )


# ── 2. feed.disapprovals (Google Commerce) ────────────────────────────────────

def check_feed_disapprovals(
    client: dict,
    vertical: str,
    today: date,
    snapshot: Optional[dict],
) -> CheckResult:
    if vertical != "ecommerce":
        return _na("feed.disapprovals")
    if not client.get("merchant_center_id"):
        return _unknown("feed.disapprovals", "Merchant Center sem conta configurada.")
    if not snapshot:
        return _unknown("feed.disapprovals", "Sem snapshot do Merchant Center no banco.")

    snap_day = snapshot.get("snapshot_date")
    if not snap_day or date.fromisoformat(snap_day) < today - timedelta(days=7):
        return _unknown(
            "feed.disapprovals",
            f"Último snapshot do Merchant Center ({snap_day}) está fora da janela de 7 dias.",
            {"snapshot_date": snap_day},
        )

    total = snapshot.get("total_products")
    disapproved = snapshot.get("disapproved_products")
    with_errors = snapshot.get("products_with_errors")
    if disapproved is None or with_errors is None or total is None:
        return _unknown(
            "feed.disapprovals",
            f"Snapshot {snap_day} sem contagens completas de reprovações e erros.",
            {"snapshot_date": snap_day},
        )

    total_int = int(total)
    dis_int = int(disapproved)
    err_int = int(with_errors)
    err_pct = round(err_int / total_int, 4) if total_int > 0 else 0.0

    if dis_int == 0 and err_int == 0:
        status = "PASS"
    elif dis_int > 0 or err_pct >= 0.10:
        status = "FAIL"
    else:
        status = "WARN"

    evidence = {
        "snapshot_date": snap_day,
        "total_products": total_int,
        "approved_products": snapshot.get("approved_products"),
        "pending_products": snapshot.get("pending_products"),
        "disapproved_products": dis_int,
        "products_with_errors": err_int,
        "error_rate": err_pct,
        "feed_health_score": snapshot.get("feed_health_score"),
    }

    findings: list[FindingSpec] = []
    if status in ("FAIL", "WARN"):
        severity = "CRITICAL" if err_pct >= 0.25 else "HIGH"
        findings.append(
            FindingSpec(
                check_id="feed.disapprovals",
                entity="catalog",
                severity=severity,
                owner="NOROLABS_MEDIA",
                summary=(
                    f"Feed do Merchant Center com {dis_int} produtos reprovados e "
                    f"{err_int}/{total_int} ({round(err_pct * 100, 1)}%) com erro no snapshot de {snap_day}."
                ),
                recommendation=(
                    "Priorizar a correção dos códigos de erro principais no Google Merchant Center "
                    "e reenviar o feed para liberar elegibilidade em Shopping e PMax."
                ),
                evidence={"check_id": "feed.disapprovals", **evidence},
                confidence="HIGH",
            )
        )

    return _make_result(
        "feed.disapprovals",
        status,
        confidence="HIGH",
        sample_coverage=1.0 if total_int > 0 else 0.0,
        evidence=evidence,
        findings=findings,
    )


# ── 3. feed.attributes (Google Commerce — Quick Win: GTIN) ────────────────────

def check_feed_attributes(
    client: dict,
    vertical: str,
    today: date,
    snapshot: Optional[dict],
    product_stats: Optional[dict[str, Any]],
) -> CheckResult:
    if vertical != "ecommerce":
        return _na("feed.attributes")
    if not client.get("merchant_center_id"):
        return _unknown("feed.attributes", "Merchant Center sem conta configurada.")
    if not snapshot:
        return _unknown("feed.attributes", "Sem snapshot do Merchant Center no banco.")

    snap_day = snapshot.get("snapshot_date")
    if not snap_day or date.fromisoformat(snap_day) < today - timedelta(days=7):
        return _unknown(
            "feed.attributes",
            f"Último snapshot do Merchant Center ({snap_day}) está fora da janela de 7 dias.",
            {"snapshot_date": snap_day},
        )
    if not product_stats or not product_stats.get("sampled"):
        return _unknown(
            "feed.attributes",
            f"Sem produtos sincronizados em merchant_products para {snap_day}.",
            {"snapshot_date": snap_day},
        )

    sampled = int(product_stats["sampled"])
    total_products = int(snapshot.get("total_products") or sampled)
    missing_gtin = int(product_stats["missing_gtin"])
    missing_brand = int(product_stats["missing_brand"])

    missing_gtin_pct = round(missing_gtin / sampled, 4)
    missing_brand_pct = round(missing_brand / sampled, 4)
    sample_cov = round(min(1.0, sampled / max(1, total_products)), 4)

    if missing_gtin_pct >= 0.20 or missing_brand_pct >= 0.20:
        status = "FAIL"
    elif missing_gtin_pct > 0.05 or missing_brand_pct > 0.05:
        status = "WARN"
    else:
        status = "PASS"

    evidence = {
        "snapshot_date": snap_day,
        "sampled_products": sampled,
        "total_products": total_products,
        "missing_gtin": missing_gtin,
        "missing_gtin_pct": missing_gtin_pct,
        "missing_brand": missing_brand,
        "missing_brand_pct": missing_brand_pct,
    }

    findings: list[FindingSpec] = []
    if missing_gtin_pct > 0.05:
        findings.append(
            FindingSpec(
                check_id="feed.attributes",
                entity="gtin",
                severity="HIGH" if missing_gtin_pct >= 0.20 else "MEDIUM",
                owner="ECOMMERCE_PLATFORM",
                summary=(
                    f"{round(missing_gtin_pct * 100, 1)}% do catálogo ({missing_gtin}/{sampled} produtos) "
                    f"está sem GTIN no Merchant Center."
                ),
                recommendation=(
                    "Preencher o GTIN (código de barras/EAN) no cadastro dos produtos na plataforma "
                    "e-commerce ou via feed complementar para melhorar elegibilidade no Shopping, PMax e IAs."
                ),
                evidence={"check_id": "feed.attributes", **evidence},
                confidence="HIGH",
            )
        )
    if missing_brand_pct > 0.05:
        findings.append(
            FindingSpec(
                check_id="feed.attributes",
                entity="brand",
                severity="MEDIUM",
                owner="ECOMMERCE_PLATFORM",
                summary=(
                    f"{round(missing_brand_pct * 100, 1)}% do catálogo ({missing_brand}/{sampled} produtos) "
                    f"está sem atributo brand no Merchant Center."
                ),
                recommendation="Preencher o fabricante/marca no cadastro dos SKUs afetados.",
                evidence={"check_id": "feed.attributes", **evidence},
                confidence="HIGH",
            )
        )

    return _make_result(
        "feed.attributes",
        status,
        confidence="HIGH",
        sample_coverage=sample_cov,
        evidence=evidence,
        findings=findings,
    )


# ── 4. feed.custom_labels (Google Commerce — Quick Win LK) ───────────────────

def check_feed_custom_labels(
    client: dict,
    vertical: str,
    today: date,
    snapshot: Optional[dict],
    product_stats: Optional[dict[str, Any]],
) -> CheckResult:
    if vertical != "ecommerce":
        return _na("feed.custom_labels")
    if not client.get("merchant_center_id"):
        return _unknown("feed.custom_labels", "Merchant Center sem conta configurada.")
    if not snapshot:
        return _unknown("feed.custom_labels", "Sem snapshot do Merchant Center no banco.")

    snap_day = snapshot.get("snapshot_date")
    if not snap_day or date.fromisoformat(snap_day) < today - timedelta(days=7):
        return _unknown(
            "feed.custom_labels",
            f"Último snapshot do Merchant Center ({snap_day}) está fora da janela de 7 dias.",
            {"snapshot_date": snap_day},
        )
    if not product_stats or not product_stats.get("sampled"):
        return _unknown(
            "feed.custom_labels",
            f"Sem produtos sincronizados em merchant_products para {snap_day}.",
            {"snapshot_date": snap_day},
        )

    sampled = int(product_stats["sampled"])
    total_products = int(snapshot.get("total_products") or sampled)
    with_labels = int(product_stats["with_custom_label"])
    coverage_pct = round(with_labels / sampled, 4)
    sample_cov = round(min(1.0, sampled / max(1, total_products)), 4)

    if coverage_pct < 0.10:
        status = "FAIL"
    elif coverage_pct < 0.50:
        status = "WARN"
    else:
        status = "PASS"

    evidence = {
        "snapshot_date": snap_day,
        "sampled_products": sampled,
        "products_with_custom_labels": with_labels,
        "custom_labels_pct": coverage_pct,
    }

    findings: list[FindingSpec] = []
    if status in ("FAIL", "WARN"):
        findings.append(
            FindingSpec(
                check_id="feed.custom_labels",
                entity="missing",
                severity="HIGH" if coverage_pct < 0.10 else "MEDIUM",
                owner="NOROLABS_MEDIA",
                summary=(
                    f"Apenas {round(coverage_pct * 100, 1)}% do catálogo ({with_labels}/{sampled} produtos) "
                    f"possui custom_label_0..2 configurado no Merchant Center."
                ),
                recommendation=(
                    "Criar regras de feed complementar para preencher custom_label_0..2 "
                    "(curva ABC / mais vendidos, faixa de preço e disponibilidade) para segmentação em PMax."
                ),
                evidence={"check_id": "feed.custom_labels", **evidence},
                confidence="HIGH",
            )
        )

    return _make_result(
        "feed.custom_labels",
        status,
        confidence="HIGH",
        sample_coverage=sample_cov,
        evidence=evidence,
        findings=findings,
    )


# ── 5. schema.product (SEO Technical — Quick Win LK) ──────────────────────────

def check_schema_product(domain: Optional[str], vertical: str) -> CheckResult:
    if vertical != "ecommerce":
        return _na("schema.product")
    if not domain:
        return _unknown("schema.product", "Domínio público indisponível.")

    home = f"https://{domain}"
    pending = [home + "/sitemap.xml"]
    visited: set[str] = set()
    products: list[str] = []

    try:
        while pending and len(visited) < 12 and len(products) < 5:
            url = pending.pop(0)
            if url in visited:
                continue
            visited.add(url)
            resp = httpx.get(url, timeout=12.0, follow_redirects=True)
            if resp.status_code != 200:
                continue
            try:
                tree = ElementTree.fromstring(resp.content)
            except ElementTree.ParseError:
                continue
            for loc in tree.findall(".//{*}loc"):
                val = (loc.text or "").strip()
                parsed = urlsplit(val)
                if parsed.scheme != "https" or parsed.hostname != domain:
                    continue
                if tree.tag.endswith("sitemapindex"):
                    pending.append(val)
                elif (
                    any(part in parsed.path for part in ("/products/", "/produto/", "/produtos/", "/product/"))
                    or parsed.path.endswith("/p")
                ):
                    products.append(val)
    except Exception as exc:
        return _make_result(
            "schema.product",
            "ERROR",
            confidence="LOW",
            evidence={"domain": domain, "reason": f"Falha ao ler sitemap ({type(exc).__name__})."},
        )

    sampled_urls: list[str] = []
    valid_urls: list[str] = []
    invalid_urls: list[str] = []

    for url in dict.fromkeys(products):
        if len(sampled_urls) >= 3:
            break
        html = schema_auditor._fetch_page(url)
        if html is None:
            continue
        sampled_urls.append(url)
        documents = schema_auditor._extract_schemas(html)
        nodes = [
            node
            for doc in documents
            for node in [doc, *doc.get("@graph", [])]
            if isinstance(node, dict)
        ]
        is_valid = False
        for node in nodes:
            kind = node.get("@type")
            if kind != "Product" and not (isinstance(kind, list) and "Product" in kind):
                continue
            offers = node.get("offers", [])
            offers = offers if isinstance(offers, list) else [offers]
            if not schema_auditor._check_product_schema([{**node, "@type": "Product"}]) and any(
                isinstance(offer, dict)
                and offer.get("@type") in ("Offer", "AggregateOffer")
                and offer.get("priceCurrency")
                and (offer.get("price") is not None or offer.get("lowPrice") is not None)
                for offer in offers
            ):
                is_valid = True
                break
        if is_valid:
            valid_urls.append(url)
        else:
            invalid_urls.append(url)

    if not sampled_urls:
        return _unknown(
            "schema.product",
            "Nenhuma página de produto verificável encontrada na amostra do sitemap.",
            {"domain": domain, "sitemaps_checked": len(visited)},
        )

    valid = len(valid_urls)
    sampled = len(sampled_urls)
    status = "PASS" if valid == sampled else ("WARN" if valid > 0 else "FAIL")
    evidence = {
        "domain": domain,
        "sampled_count": sampled,
        "valid_count": valid,
        "valid_urls": valid_urls,
        "invalid_urls": invalid_urls,
    }

    findings: list[FindingSpec] = []
    if status in ("FAIL", "WARN"):
        findings.append(
            FindingSpec(
                check_id="schema.product",
                entity="sitemap_sample",
                severity="HIGH" if valid == 0 else "MEDIUM",
                owner="DEVELOPER",
                summary=(
                    f"Schema Product + Offer válido em apenas {valid}/{sampled} páginas de produto "
                    f"amostradas em {domain}."
                ),
                recommendation=(
                    "Corrigir o template JSON-LD de produto para emitir `@type: Product` com "
                    "`offers` (`Offer`/`AggregateOffer`), `price`, `priceCurrency`, `availability` e `sku`/`gtin`."
                ),
                evidence={"check_id": "schema.product", **evidence},
                confidence="HIGH",
            )
        )

    return _make_result(
        "schema.product",
        status,
        confidence="HIGH",
        sample_coverage=round(valid / sampled, 4) if sampled else None,
        evidence=evidence,
        findings=findings,
    )


# ── 6. schema.local (SEO Technical — Clínica) ─────────────────────────────────

def check_schema_local(domain: Optional[str], vertical: str) -> CheckResult:
    if vertical != "clinica":
        return _na("schema.local")
    if not domain:
        return _unknown("schema.local", "Domínio público indisponível.")

    home = f"https://{domain}"
    html = schema_auditor._fetch_page(home)
    if html is None:
        return _unknown("schema.local", f"Página inicial {home} indisponível para leitura.")

    documents = schema_auditor._extract_schemas(html)
    nodes = [
        node
        for doc in documents
        for node in [doc, *doc.get("@graph", [])]
        if isinstance(node, dict)
    ]
    local_types = {"LocalBusiness", "MedicalBusiness", "MedicalClinic", "Physician", "Dentist"}
    typed = [
        node
        for node in nodes
        if schema_auditor._schema_types([{k: v for k, v in node.items() if k != "@graph"}]) & local_types
    ]

    if not typed:
        evidence = {"domain": domain, "local_nodes_found": 0}
        return _make_result(
            "schema.local",
            "FAIL",
            confidence="HIGH",
            sample_coverage=1.0,
            evidence=evidence,
            findings=[
                FindingSpec(
                    check_id="schema.local",
                    entity="homepage",
                    severity="HIGH",
                    owner="DEVELOPER",
                    summary=f"Página inicial de {domain} sem JSON-LD MedicalClinic / LocalBusiness.",
                    recommendation=(
                        "Adicionar marcação JSON-LD `MedicalClinic` / `Physician` na página inicial "
                        "com nome institucional, endereço cadastrado e telefone."
                    ),
                    evidence={"check_id": "schema.local", **evidence},
                    confidence="HIGH",
                    regulatory_review=True,
                )
            ],
        )

    has_name_and_address = any(node.get("name") and node.get("address") for node in typed)
    evidence = {
        "domain": domain,
        "local_nodes_found": len(typed),
        "has_name_and_address": has_name_and_address,
    }
    if not has_name_and_address:
        return _make_result(
            "schema.local",
            "WARN",
            confidence="HIGH",
            sample_coverage=1.0,
            evidence=evidence,
            findings=[
                FindingSpec(
                    check_id="schema.local",
                    entity="homepage_incomplete",
                    severity="MEDIUM",
                    owner="DEVELOPER",
                    summary=f"JSON-LD local encontrado em {domain}, porém sem nome e endereço completos.",
                    recommendation=(
                        "Completar os campos `name` e `address` (`PostalAddress`) no JSON-LD "
                        "institucional da página inicial."
                    ),
                    evidence={"check_id": "schema.local", **evidence},
                    confidence="HIGH",
                    regulatory_review=True,
                )
            ],
        )

    return _make_result(
        "schema.local",
        "PASS",
        confidence="HIGH",
        sample_coverage=1.0,
        evidence=evidence,
    )


# ── 7. access.robots (SEO Technical) ──────────────────────────────────────────

def check_access_robots(domain: Optional[str]) -> CheckResult:
    if not domain:
        return _unknown("access.robots", "Domínio público indisponível.")

    res = robots_validator.validate_robots_txt(domain)
    error = res.get("fetch_error")
    if error:
        if error in {"HTTP 401", "HTTP 403", "HTTP 429"}:
            return _unknown("access.robots", f"Acesso ao robots.txt bloqueado ({error}).", {"domain": domain})
        if error in {"HTTP 404", "HTTP 410"}:
            evidence = {"domain": domain, "fetch_error": error}
            return _make_result(
                "access.robots",
                "WARN",
                confidence="HIGH",
                sample_coverage=1.0,
                evidence=evidence,
                findings=[
                    FindingSpec(
                        check_id="access.robots",
                        entity="missing",
                        severity="LOW",
                        owner="DEVELOPER",
                        summary=f"robots.txt ausente em https://{domain}/robots.txt ({error}).",
                        recommendation="Publicar robots.txt explícito liberando Googlebot e crawlers de IA (GPTBot, PerplexityBot, ClaudeBot) e apontando para o sitemap.",
                        evidence={"check_id": "access.robots", **evidence},
                        confidence="HIGH",
                    )
                ],
            )
        return _make_result(
            "access.robots",
            "ERROR",
            confidence="LOW",
            evidence={"domain": domain, "reason": f"Falha técnica ao consultar robots.txt ({error})."},
        )

    blocked = [b["name"] for b in (res.get("bots") or []) if b.get("blocked")]
    evidence = {
        "domain": domain,
        "bots_checked": len(res.get("bots") or []),
        "blocked_bots": blocked,
    }
    if blocked:
        return _make_result(
            "access.robots",
            "FAIL",
            confidence="HIGH",
            sample_coverage=1.0,
            evidence=evidence,
            findings=[
                FindingSpec(
                    check_id="access.robots",
                    entity="blocked_crawlers",
                    severity="HIGH",
                    owner="DEVELOPER",
                    summary=f"robots.txt de {domain} bloqueia crawlers relevantes: {', '.join(blocked)}.",
                    recommendation="Revisar regras Disallow no robots.txt para liberar os crawlers bloqueados nas páginas públicas.",
                    evidence={"check_id": "access.robots", **evidence},
                    confidence="HIGH",
                )
            ],
        )

    return _make_result(
        "access.robots",
        "PASS",
        confidence="HIGH",
        sample_coverage=1.0,
        evidence=evidence,
    )


# ── 8. perf.cwv (SEO Technical — inclui LCP mobile 3,2s da LK) ───────────────

def check_perf_cwv(
    sb,
    client: dict,
    domain: Optional[str],
    today: date,
    *,
    run_live: bool = True,
) -> CheckResult:
    if not domain:
        return _unknown("perf.cwv", "Domínio público indisponível.")

    cwv_data: Optional[dict[str, Any]] = None
    source = "cached_technical_seo_checks"

    # Prefer recent cached result (<= 7 days) with real numeric scores on matching host
    cached_rows = (
        sb.table("technical_seo_checks")
        .select("status,data,checked_at")
        .eq("client_id", client["id"])
        .eq("check_type", "core_web_vitals")
        .limit(1)
        .execute()
    ).data or []

    if cached_rows:
        row = cached_rows[0]
        checked_at_raw = row.get("checked_at") or ""
        data = row.get("data") or {}
        cached_host = (urlsplit(data.get("url") or "").hostname or "").lower()
        fresh = False
        if checked_at_raw:
            try:
                checked_dt = datetime.fromisoformat(checked_at_raw.replace("Z", "+00:00")).date()
                fresh = checked_dt >= today - timedelta(days=7)
            except ValueError:
                fresh = False
        mob_perf = (data.get("mobile") or {}).get("performance")
        desk_perf = (data.get("desktop") or {}).get("performance")
        if fresh and cached_host == domain.lower() and (mob_perf is not None or desk_perf is not None):
            cwv_data = data

    if cwv_data is None:
        if not run_live:
            return _unknown("perf.cwv", "Sem leitura recente de PageSpeed (Core Web Vitals).")
        source = "live_pagespeed"
        cwv_data = core_web_vitals.check_client(client["id"], site_url=f"https://{domain}")

    mob = cwv_data.get("mobile") or {}
    desk = cwv_data.get("desktop") or {}
    mob_perf = mob.get("performance")
    desk_perf = desk.get("performance")

    if cwv_data.get("status") == "unknown" or (mob_perf is None and desk_perf is None):
        return _unknown(
            "perf.cwv",
            mob.get("error") or desk.get("error") or "PageSpeed Insights indisponível ou sem score válido.",
            {"url": cwv_data.get("url") or f"https://{domain}", "source": source},
        )

    lcp_metric = (mob.get("metrics") or {}).get("lcp") or {}
    cls_metric = (mob.get("metrics") or {}).get("cls") or {}
    lcp_ms = lcp_metric.get("value")
    lcp_display = lcp_metric.get("display")
    cls_val = cls_metric.get("value")

    desk_lcp_metric = (desk.get("metrics") or {}).get("lcp") or {}
    evidence = {
        "url": cwv_data.get("url") or f"https://{domain}",
        "source": source,
        "mobile_performance": mob_perf,
        "desktop_performance": desk_perf,
        "mobile_lcp_ms": lcp_ms,
        "mobile_lcp_display": lcp_display,
        "mobile_cls": cls_val,
        "desktop_lcp_ms": desk_lcp_metric.get("value"),
        "desktop_lcp_display": desk_lcp_metric.get("display"),
    }

    findings: list[FindingSpec] = []
    lcp_poor = lcp_ms is not None and float(lcp_ms) > _CWV_LCP_POOR_MS
    lcp_warn = lcp_ms is not None and float(lcp_ms) > _CWV_LCP_GOOD_MS
    perf_poor = mob_perf is not None and float(mob_perf) < 0.50
    perf_warn = mob_perf is not None and float(mob_perf) < 0.90

    if lcp_poor or perf_poor:
        status = "FAIL"
    elif lcp_warn or perf_warn:
        status = "WARN"
    else:
        status = "PASS"

    if lcp_warn:
        lcp_sec = round(float(lcp_ms) / 1000.0, 1)
        lcp_str = f"{lcp_sec:.1f}".replace(".", ",")
        findings.append(
            FindingSpec(
                check_id="perf.cwv",
                entity="lcp_mobile",
                severity="HIGH" if lcp_poor else "MEDIUM",
                owner="DEVELOPER",
                summary=(
                    f"LCP mobile em {lcp_str} s em {evidence['url']} "
                    f"(acima da meta de 2,5 s do Core Web Vitals)."
                ),
                recommendation=(
                    "Otimizar o elemento hero acima da dobra no mobile (preload da imagem LCP, "
                    "compressão WebP/AVIF e redução de scripts que bloqueiam renderização) "
                    "para trazer o LCP abaixo de 2,5 s."
                ),
                evidence={"check_id": "perf.cwv", **evidence},
                confidence="HIGH",
            )
        )
    elif perf_poor or perf_warn:
        score_100 = int(round(float(mob_perf) * 100))
        findings.append(
            FindingSpec(
                check_id="perf.cwv",
                entity="mobile_performance",
                severity="HIGH" if perf_poor else "MEDIUM",
                owner="DEVELOPER",
                summary=f"Performance mobile em {score_100}/100 no PageSpeed para {evidence['url']}.",
                recommendation="Revisar oportunidades do Lighthouse mobile (JS não utilizado, imagens e TBT).",
                evidence={"check_id": "perf.cwv", **evidence},
                confidence="HIGH",
            )
        )

    return _make_result(
        "perf.cwv",
        status,
        confidence="HIGH",
        sample_coverage=1.0,
        evidence=evidence,
        findings=findings,
    )


# ── 9 & 10. local.gbp_complete & rep.reviews (Local & Reputation) ─────────────

def _check_gbp(slug: str, vertical: str, today: date, *, reviews: bool) -> CheckResult:
    check_id = "rep.reviews" if reviews else "local.gbp_complete"
    if not reviews and vertical != "clinica":
        return _na(check_id)

    prefix = "PRESENCE_GBP_" + slug.upper().replace("-", "_")
    location = os.getenv(prefix + "_LOCATION")
    access_token = os.getenv(prefix + "_TOKEN")
    if not location or not access_token:
        reason = (
            "Sem integração autorizada de avaliações (Google Business Profile / reviews)."
            if reviews
            else "Sem integração autorizada com o Perfil da Empresa no Google (GBP)."
        )
        return _unknown(check_id, reason)

    match = re.fullmatch(r"accounts/([0-9]+)/locations/([0-9]+)", location)
    if not match:
        return _make_result(
            check_id,
            "ERROR",
            confidence="LOW",
            evidence={"reason": "Referência de localização do Perfil da Empresa inválida."},
        )

    if reviews:
        url = f"https://mybusiness.googleapis.com/v4/{location}/reviews"
        params = {
            "orderBy": "updateTime desc",
            "pageSize": 1,
            "fields": "averageRating,totalReviewCount,reviews(createTime,updateTime)",
        }
    else:
        url = f"https://mybusinessbusinessinformation.googleapis.com/v1/locations/{match[2]}"
        params = {"readMask": "title,categories,phoneNumbers,websiteUri,regularHours,storefrontAddress"}

    try:
        resp = httpx.get(url, params=params, timeout=15.0, headers={"Authorization": f"Bearer {access_token}"})
        if resp.status_code in {401, 403, 404}:
            return _unknown(check_id, "Conta sem acesso autorizado à localização do Perfil da Empresa.")
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:
        return _make_result(
            check_id,
            "ERROR",
            confidence="LOW",
            evidence={"reason": f"Erro ao consultar Google Business Profile ({type(exc).__name__})."},
        )

    if not reviews:
        fields = ("title", "categories", "phoneNumbers", "websiteUri", "regularHours", "storefrontAddress")
        missing = [f for f in fields if not data.get(f)]
        ev = {"checked_fields": len(fields), "missing_fields": missing}
        if missing:
            return _make_result(
                check_id,
                "WARN",
                confidence="HIGH",
                sample_coverage=1.0,
                evidence=ev,
                findings=[
                    FindingSpec(
                        check_id=check_id,
                        entity="profile_fields",
                        severity="HIGH",
                        owner="CLIENT",
                        summary=f"Perfil da Empresa no Google com campos ausentes: {', '.join(missing)}.",
                        recommendation="Completar os campos institucionais ausentes no Perfil da Empresa no Google.",
                        evidence={"check_id": check_id, **ev},
                        confidence="HIGH",
                        regulatory_review=(vertical == "clinica"),
                    )
                ],
            )
        return _make_result(check_id, "PASS", confidence="HIGH", sample_coverage=1.0, evidence=ev)

    if "totalReviewCount" not in data:
        return _unknown(check_id, "A API do Perfil da Empresa não retornou contagem de avaliações.")
    count = int(data["totalReviewCount"] or 0)
    rating = data.get("averageRating")
    latest = (data.get("reviews") or [{}])[0].get("updateTime")
    recent = bool(latest and date.fromisoformat(latest[:10]) >= today - timedelta(days=90))
    ev = {"total_reviews": count, "average_rating": rating, "latest_review_date": latest[:10] if latest else None}
    if count > 0 and recent:
        return _make_result(check_id, "PASS", confidence="HIGH", sample_coverage=1.0, evidence=ev)
    return _make_result(
        check_id,
        "WARN",
        confidence="HIGH",
        sample_coverage=1.0,
        evidence=ev,
        findings=[
            FindingSpec(
                check_id=check_id,
                entity="volume_recency",
                severity="MEDIUM",
                owner="CLIENT",
                summary=f"Avaliações no Google com baixo volume ou sem recência (total={count}).",
                recommendation="Estruturar rotina informativa de convite para avaliação pós-atendimento.",
                evidence={"check_id": check_id, **ev},
                confidence="HIGH",
                regulatory_review=(vertical == "clinica"),
            )
        ],
    )


# ── 11. track.ai_sources (Measurement — GA4) ──────────────────────────────────

def check_track_ai_sources(client: dict, today: date) -> CheckResult:
    raw_token = client.get("google_ads_refresh_token")
    prop = client.get("ga4_property_id")
    token = crypto.decrypt_secret(raw_token) if raw_token else None
    if not token or not prop:
        return _unknown("track.ai_sources", "Propriedade GA4 ou refresh token Google indisponível.")

    if client.get("ga4_reporting_enabled") is False:
        return _unknown(
            "track.ai_sources",
            "GA4 configurado na conta, porém ga4_reporting_enabled está desabilitado para este cliente.",
            {"ga4_property_id": prop, "ga4_reporting_enabled": False},
        )

    res = ga4_reporting.fetch_ai_traffic(prop, token, today - timedelta(days=28), today - timedelta(days=1))
    if res.get("error"):
        err = str(res["error"])
        if err in {"token_refresh_failed", "GA4 HTTP 401", "GA4 HTTP 403", "GA4 HTTP 404"}:
            return _unknown("track.ai_sources", f"Acesso ao GA4 indisponível ({err}).", {"ga4_property_id": prop})
        return _make_result(
            "track.ai_sources",
            "ERROR",
            confidence="LOW",
            evidence={"ga4_property_id": prop, "reason": f"Erro técnico ao consultar GA4 ({err})."},
        )

    summary = res.get("summary") or {}
    sessions = int(summary.get("sessions") or 0)
    conversions = int(summary.get("conversions") or 0)
    revenue = float(summary.get("revenue") or 0.0)
    evidence = {
        "ga4_property_id": prop,
        "window_days": 28,
        "ai_sessions": sessions,
        "ai_conversions": conversions,
        "ai_revenue": round(revenue, 2),
        "sources_count": len(res.get("by_source") or []),
    }

    if sessions > 0:
        return _make_result(
            "track.ai_sources",
            "PASS",
            confidence="HIGH",
            sample_coverage=1.0,
            evidence=evidence,
        )

    return _make_result(
        "track.ai_sources",
        "WARN",
        confidence="MEDIUM",
        sample_coverage=1.0,
        evidence=evidence,
        findings=[
            FindingSpec(
                check_id="track.ai_sources",
                entity="zero_sessions",
                severity="MEDIUM",
                owner="NOROLABS_TRACKING",
                summary="GA4 respondeu normalmente nos últimos 28 dias, mas registrou 0 sessões atribuídas a origens de IA.",
                recommendation=(
                    "Validar se referrers de IA (chatgpt.com, perplexity.ai, gemini.google.com, claude.ai) "
                    "estão preservados sem strip de referrer e acompanhar após melhorar presença nas IAs."
                ),
                evidence={"check_id": "track.ai_sources", **evidence},
                confidence="MEDIUM",
            )
        ],
    )


# ── 12. search_console.health (Measurement — GSC) ─────────────────────────────

def check_search_console_health(sb, client: dict, today: date) -> CheckResult:
    site_url = client.get("search_console_site_url")
    if not site_url:
        return _unknown(
            "search_console.health",
            "Google Search Console não conectado — pendente liberação de acesso e configuração de propriedade.",
        )

    snaps = (
        sb.table("search_console_daily_snapshots")
        .select("date,total_impressions,total_clicks,unique_queries,unique_pages,ai_overview_appearances")
        .eq("client_id", client["id"])
        .order("date", desc=True)
        .limit(1)
        .execute()
    ).data or []

    if not snaps:
        evidence = {"site_url": site_url, "latest_snapshot_date": None}
        return _make_result(
            "search_console.health",
            "WARN",
            confidence="HIGH",
            sample_coverage=0.0,
            evidence=evidence,
            findings=[
                FindingSpec(
                    check_id="search_console.health",
                    entity="no_snapshots",
                    severity="MEDIUM",
                    owner="NOROLABS_TRACKING",
                    summary=f"Search Console configurado ({site_url}), mas sem snapshots diários coletados.",
                    recommendation="Executar sincronização inicial do Search Console e validar escopo webmasters.readonly.",
                    evidence={"check_id": "search_console.health", **evidence},
                    confidence="HIGH",
                )
            ],
        )

    latest = snaps[0]
    snap_date = latest["date"]
    stale = date.fromisoformat(snap_date) < today - timedelta(days=7)
    evidence = {
        "site_url": site_url,
        "latest_snapshot_date": snap_date,
        "total_impressions": latest.get("total_impressions"),
        "total_clicks": latest.get("total_clicks"),
        "unique_queries": latest.get("unique_queries"),
        "unique_pages": latest.get("unique_pages"),
        "ai_overview_appearances": latest.get("ai_overview_appearances"),
    }
    if stale:
        return _make_result(
            "search_console.health",
            "WARN",
            confidence="HIGH",
            sample_coverage=1.0,
            evidence=evidence,
            findings=[
                FindingSpec(
                    check_id="search_console.health",
                    entity="stale",
                    severity="LOW",
                    owner="NOROLABS_TRACKING",
                    summary=f"Último snapshot do Search Console ({snap_date}) está defasado há mais de 7 dias.",
                    recommendation="Verificar execução do job search_console_daily_sync em core_job_runs.",
                    evidence={"check_id": "search_console.health", **evidence},
                    confidence="HIGH",
                )
            ],
        )

    return _make_result(
        "search_console.health",
        "PASS",
        confidence="HIGH",
        sample_coverage=1.0,
        evidence=evidence,
    )


def run_all_checks(
    sb,
    client: dict,
    *,
    vertical: str,
    domain: Optional[str],
    today: date,
    run_cwv_live: bool = True,
) -> list[CheckResult]:
    """Execute all pilot checks with fault isolation (one failing check never aborts the audit)."""
    slug = client.get("client_id") or client.get("pixel_id") or str(client["id"])

    # Shared Merchant snapshot + single lightweight batch scan over merchant_products
    mc_snapshot: Optional[dict] = None
    mc_stats: Optional[dict[str, Any]] = None
    if vertical == "ecommerce" and client.get("merchant_center_id"):
        try:
            mc_snapshot = merchant_center.get_latest_snapshot(client["id"])
            if mc_snapshot and mc_snapshot.get("snapshot_date"):
                snap_day = mc_snapshot["snapshot_date"]
                if date.fromisoformat(snap_day) >= today - timedelta(days=7):
                    mc_stats = load_merchant_product_stats(sb, client["id"], snap_day)
        except Exception as exc:
            logger.warning("noro_presence: merchant prefetch failed for %s: %s", slug, exc)

    def _safe(check_id: str, fn) -> CheckResult:
        try:
            return fn()
        except Exception as exc:
            logger.warning("noro_presence: check %s failed for %s: %s", check_id, slug, exc)
            return _make_result(
                check_id,
                "ERROR",
                confidence="LOW",
                evidence={"reason": f"Exceção inesperada ({type(exc).__name__})."},
            )

    return [
        _safe("geo.appearance", lambda: check_geo_appearance(sb, client, vertical, today)),
        _safe("feed.disapprovals", lambda: check_feed_disapprovals(client, vertical, today, mc_snapshot)),
        _safe("feed.attributes", lambda: check_feed_attributes(client, vertical, today, mc_snapshot, mc_stats)),
        _safe("feed.custom_labels", lambda: check_feed_custom_labels(client, vertical, today, mc_snapshot, mc_stats)),
        _safe("schema.product", lambda: check_schema_product(domain, vertical)),
        _safe("schema.local", lambda: check_schema_local(domain, vertical)),
        _safe("access.robots", lambda: check_access_robots(domain)),
        _safe("perf.cwv", lambda: check_perf_cwv(sb, client, domain, today, run_live=run_cwv_live)),
        _safe("local.gbp_complete", lambda: _check_gbp(slug, vertical, today, reviews=False)),
        _safe("rep.reviews", lambda: _check_gbp(slug, vertical, today, reviews=True)),
        _safe("track.ai_sources", lambda: check_track_ai_sources(client, today)),
        _safe("search_console.health", lambda: check_search_console_health(sb, client, today)),
    ]

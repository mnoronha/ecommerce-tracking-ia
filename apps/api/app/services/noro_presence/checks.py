"""Individual AI Presence checks (9 Phase 0 checks + LK quick wins + CWV + GSC health).

Calibration (v1.1):
- Feed checks (`feed.disapprovals`, `feed.attributes`, `feed.custom_labels`) separate
  `online` vs `local` channels, score & set primary severity from `online`, emit
  dedicated findings per channel, and cite `store_code` / unverified local inventory
  for local channel issues.
- `geo.appearance` classifies every prompt as `marca`, `categoria`, or `comparacao`,
  records presence, Share of Voice, and cited competitors by intent and surface,
  scores strictly on non-brand (`categoria` + `comparacao`) queries, and keeps
  brand-query (`marca`) presence strictly informational.
"""

from __future__ import annotations

import logging
import os
import re
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional
from urllib.parse import urlsplit
from xml.etree import ElementTree

import httpx

from ...database import paginate_query
from .. import core_web_vitals, crypto, ga4_reporting, merchant_center, robots_validator, schema_auditor
from .anvisa import is_anvisa_regulated_client
from .appearance_period import compare_appearance_periods, summarize_appearance_period
from .business_profile import worker_credentials
from .discovery import bing_index_evidence, citable_content_sample, validate_answers_with_ai
from .models import CHECK_CATALOG, CheckResult, FindingSpec

logger = logging.getLogger(__name__)

_PRODUCT_BATCH_SIZE = 1000
_PRODUCT_MAX_ROWS = 25000
_ISSUE_MAX_ROWS = 60000
_CWV_LCP_GOOD_MS = 2500.0
_CWV_LCP_POOR_MS = 4000.0

# Non-competitor third-party domains (CDNs, search engines, social, press, regulators, directories)
_NON_COMPETITOR_DOMAINS: frozenset[str] = frozenset({
    "images.openai.com",
    "google.com",
    "google.com.br",
    "youtube.com",
    "instagram.com",
    "facebook.com",
    "linkedin.com",
    "pt.linkedin.com",
    "tiktok.com",
    "x.com",
    "twitter.com",
    "reddit.com",
    "pinterest.com",
    "fr.pinterest.com",
    "linktr.ee",
    "waze.com",
    "reclameaqui.com.br",
    "jusbrasil.com.br",
    "siteconfiavel.com.br",
    "ehconfiavel.com.br",
    "portal.cfm.org.br",
    "cirurgiaplastica.org.br",
    "restrito.cirurgiaplastica.org.br",
    "sbcp-sp.org.br",
    "sbcp-sc.org.br",
    "cremesp.org.br",
    "guiamedico.cremesp.org.br",
    "cremesp.com",
    "crm.com.br",
    "doctoralia.com.br",
    "boaconsulta.com",
    "medifinder.com",
    "ondoctor.app",
    "fresha.com",
    "elle.com.br",
    "vogue.globo.com",
    "glamour.globo.com",
    "revistamarieclaire.globo.com",
    "gq.globo.com",
    "stealthelook.com.br",
    "capricho.abril.com.br",
    "claudia.abril.com.br",
    "harpersbazaar.uol.com.br",
    "agora.folha.uol.com.br",
    "estadao.com.br",
    "metropoles.com",
    "em.com.br",
    "gauchazh.clicrbs.com.br",
    "gazetadepinheiros.com.br",
    "manualdohomemmoderno.com.br",
    "followthecolours.com.br",
    "versatille.com",
    "minhavida.com.br",
    "tuasaude.com",
    "bula.com.br",
    "scirp.org",
    "nojardins.com.br",
    "mail.nojardins.com.br",
    "api.mziq.com",
    "assets-global.website-files.com",
    "portal.fazenda.sp.gov.br",
})

_NON_COMPETITOR_SUFFIXES: tuple[str, ...] = (
    ".gov.br",
    ".edu.br",
    ".openai.com",
    ".googleusercontent.com",
    ".dataforseo.com",
)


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


def _normalize_host(url_or_domain: Optional[str]) -> str:
    if not url_or_domain:
        return ""
    raw = str(url_or_domain).strip().removeprefix("sc-domain:").strip()
    if not raw:
        return ""
    host = (urlsplit(raw if "://" in raw else f"https://{raw}").hostname or "").lower()
    return host.removeprefix("www.")


def _empty_channel_bucket() -> dict[str, Any]:
    return {
        "total": 0,
        "missing_gtin": 0,
        "missing_brand": 0,
        "with_custom_label": 0,
        "approved_only": 0,
        "pending_only": 0,
        "disapproved": 0,
        "products_with_errors": 0,
        "products_with_warnings": 0,
        "top_error_codes": {},
    }


def load_merchant_channel_stats(sb, client_id: str, snapshot_date: str) -> dict[str, Any]:
    """
    Lightweight paginated scan over `merchant_products`, `merchant_product_statuses`,
    and `merchant_product_issues` for one snapshot_date, split strictly by channel
    (`online` vs `local`). Never loads `raw_data`.
    """
    channels: dict[str, dict[str, Any]] = {}
    product_channel: dict[str, str] = {}

    # 1. Scan merchant_products (product_id, channel, gtin, brand, custom_label_0..2)
    offset = 0
    while offset < _PRODUCT_MAX_ROWS:
        rows = (
            sb.table("merchant_products")
            .select("product_id,channel,gtin,brand,custom_label_0,custom_label_1,custom_label_2")
            .eq("client_id", client_id)
            .eq("snapshot_date", snapshot_date)
            .order("product_id")
            .range(offset, offset + _PRODUCT_BATCH_SIZE - 1)
            .execute()
        ).data or []
        if not rows:
            break
        for row in rows:
            ch = (row.get("channel") or "online").strip().lower() or "online"
            bucket = channels.setdefault(ch, _empty_channel_bucket())
            pid = row.get("product_id")
            if pid:
                product_channel[pid] = ch
            bucket["total"] += 1
            if not (row.get("gtin") or "").strip():
                bucket["missing_gtin"] += 1
            if not (row.get("brand") or "").strip():
                bucket["missing_brand"] += 1
            if any(
                (row.get(k) or "").strip()
                for k in ("custom_label_0", "custom_label_1", "custom_label_2")
            ):
                bucket["with_custom_label"] += 1
        if len(rows) < _PRODUCT_BATCH_SIZE:
            break
        offset += _PRODUCT_BATCH_SIZE

    if not channels:
        return {"sampled": 0, "channels": {}, "has_status_split": False}

    # 2. Scan merchant_product_statuses via keyset pagination (id > last_id) to avoid OFFSET timeouts
    prod_flags: dict[str, dict[str, bool]] = {}
    last_id: Optional[str] = None
    scanned_statuses = 0
    while scanned_statuses < 150_000:
        try:
            q = (
                sb.table("merchant_product_statuses")
                .select("id,product_id,approval_status")
                .eq("client_id", client_id)
                .eq("snapshot_date", snapshot_date)
                .order("id")
                .limit(_PRODUCT_BATCH_SIZE)
            )
            if last_id:
                q = q.gt("id", last_id)
            s_rows = q.execute().data or []
        except Exception as exc:
            logger.warning("noro_presence: statuses scan failed: %s", exc)
            break
        if not s_rows:
            break
        last_id = s_rows[-1]["id"]
        scanned_statuses += len(s_rows)
        for r in s_rows:
            pid = r.get("product_id")
            if not pid:
                continue
            st = (r.get("approval_status") or "").lower()
            flags = prod_flags.setdefault(pid, {"dis": False, "pend": False, "app": False})
            if st == "disapproved":
                flags["dis"] = True
            elif st == "pending":
                flags["pend"] = True
            elif st == "approved":
                flags["app"] = True
        if len(s_rows) < _PRODUCT_BATCH_SIZE:
            break

    has_status_split = bool(prod_flags)
    for pid, flags in prod_flags.items():
        ch = product_channel.get(pid, "online")
        bucket = channels.setdefault(ch, _empty_channel_bucket())
        if flags["dis"]:
            bucket["disapproved"] += 1
        elif flags["pend"]:
            bucket["pending_only"] += 1
        elif flags["app"]:
            bucket["approved_only"] += 1

    # 3. Scan merchant_product_issues (errors only, keyset pagination id > last_id)
    err_prods_by_ch: dict[str, set[str]] = {}
    err_codes_by_ch: dict[str, dict[str, set[str]]] = {}
    last_id = None
    scanned_issues = 0
    while scanned_issues < 150_000:
        try:
            q = (
                sb.table("merchant_product_issues")
                .select("id,product_id,severity,code")
                .eq("client_id", client_id)
                .eq("snapshot_date", snapshot_date)
                .eq("severity", "error")
                .order("id")
                .limit(_PRODUCT_BATCH_SIZE)
            )
            if last_id:
                q = q.gt("id", last_id)
            i_rows = q.execute().data or []
        except Exception as exc:
            logger.warning("noro_presence: issues scan failed: %s", exc)
            break
        if not i_rows:
            break
        last_id = i_rows[-1]["id"]
        scanned_issues += len(i_rows)
        for r in i_rows:
            pid = r.get("product_id")
            if not pid:
                continue
            ch = product_channel.get(pid, "online")
            code = (r.get("code") or "unknown").strip()
            err_prods_by_ch.setdefault(ch, set()).add(pid)
            err_codes_by_ch.setdefault(ch, {}).setdefault(code, set()).add(pid)
        if len(i_rows) < _PRODUCT_BATCH_SIZE:
            break

    for ch, bucket in channels.items():
        bucket["products_with_errors"] = len(err_prods_by_ch.get(ch, set()))
        bucket["products_with_warnings"] = 0
        code_counts = {
            code: len(pids)
            for code, pids in sorted(
                (err_codes_by_ch.get(ch) or {}).items(),
                key=lambda kv: len(kv[1]),
                reverse=True,
            )[:8]
        }
        bucket["top_error_codes"] = code_counts

    total_sampled = sum(b["total"] for b in channels.values())
    return {
        "sampled": total_sampled,
        "channels": channels,
        "has_status_split": has_status_split,
    }


# ── Intent & Competitor helpers for geo.appearance ────────────────────────────

def classify_prompt_intent(
    category: Optional[str],
    intent: Optional[str],
    prompt_text: str,
    brand_names: list[str],
) -> str:
    """Classify a prompt into one of the 3 canonical PRD intents: `marca`, `categoria`, `comparacao`."""
    cat = (category or "").strip().lower()
    if cat == "marca":
        return "marca"
    if cat in ("comparacao", "comparação"):
        return "comparacao"

    txt = (prompt_text or "").strip()
    for name in brand_names:
        cleaned = (name or "").strip()
        if len(cleaned) >= 3 and re.search(rf"(?<!\w){re.escape(cleaned)}(?!\w)", txt, re.IGNORECASE):
            return "marca"

    low = txt.lower()
    if any(kw in low for kw in ("compare ", "comparar ", "melhores lojas", "principais marcas")):
        return "comparacao"

    return "categoria"


def _is_competitor_host(host: str, own_hosts: set[str]) -> bool:
    if not host or "." not in host:
        return False
    if host in own_hosts or host in _NON_COMPETITOR_DOMAINS:
        return False
    if any(host.endswith(sfx) for sfx in _NON_COMPETITOR_SUFFIXES):
        return False
    # Exclude own-brand alternate domains containing own brand root (e.g. dipua.us, clinicadrtarciocaetano.com.br)
    for oh in own_hosts:
        root = oh.split(".")[0]
        if len(root) >= 5 and root in host:
            return False
    return True


def _extract_competitors_from_row(row: dict, own_hosts: set[str]) -> list[str]:
    """Return deduplicated competitor hosts cited in one `ai_visibility_metrics` row."""
    cited = row.get("cited_sources") or []
    found: set[str] = set()
    for item in cited:
        url = item.get("url") if isinstance(item, dict) else (item if isinstance(item, str) else None)
        host = _normalize_host(url)
        if _is_competitor_host(host, own_hosts):
            found.add(host)
    return sorted(found)


def _summarize_geo_bucket(rows: list[dict], own_hosts: set[str]) -> dict[str, Any]:
    total = len(rows)
    mentioned = sum(1 for r in rows if r.get("own_brand_mentioned") is True)
    rate = round(mentioned / total, 4) if total > 0 else None

    comp_counter: Counter[str] = Counter()
    total_comp_appearances = 0
    for r in rows:
        comps = _extract_competitors_from_row(r, own_hosts)
        for c in comps:
            comp_counter[c] += 1
            total_comp_appearances += 1

    sov_denom = mentioned + total_comp_appearances
    share_of_voice = round(mentioned / sov_denom, 4) if sov_denom > 0 else None
    top_competitors = [
        {"domain": dom, "mentions": cnt}
        for dom, cnt in comp_counter.most_common(8)
    ]
    return {
        "total": total,
        "mentioned": mentioned,
        "appearance_rate": rate,
        "competitor_mentions": total_comp_appearances,
        "share_of_voice": share_of_voice,
        "top_competitors": top_competitors,
    }


# ── 1. geo.appearance (AI Visibility — non-brand score + intent/SoV split) ───

def check_geo_appearance(sb, client: dict, vertical: str, today: date) -> CheckResult:
    start = today - timedelta(days=29)
    previous_start = start - timedelta(days=30)
    rows = paginate_query(
        lambda: sb.table("ai_visibility_metrics")
        .select("prompt_id,platform,own_brand_mentioned,cited_sources,date,collection_location_code")
        .eq("client_id", client["id"])
        .gte("date", previous_start.isoformat())
        .lte("date", today.isoformat())
    )

    valid = [r for r in rows if r.get("own_brand_mentioned") is not None and r.get("date")]
    municipal_rows = [r for r in valid if r.get("collection_location_code") == 1001771]
    valid = [r for r in valid if r.get("collection_location_code") != 1001771]
    current_rows = [r for r in valid if start.isoformat() <= r["date"] <= today.isoformat()]
    if not current_rows:
        return _unknown(
            "geo.appearance",
            "Sem coleta DataForSEO / AI Visibility nos últimos 30 dias.",
            {"window_days": 30, "rows_found": 0},
        )

    # Load prompts + own brand/domain metadata for intent classification & competitor filtering
    prompts_rows = paginate_query(
        lambda: sb.table("ai_visibility_prompts")
        .select("id,prompt_text,category,intent")
        .eq("client_id", client["id"])
    )
    prompt_by_id = {p["id"]: p for p in prompts_rows}

    brand_rows = paginate_query(
        lambda: sb.table("ai_visibility_brands")
        .select("brand_name,brand_aliases,website_url,is_own_brand")
        .eq("client_id", client["id"])
        .eq("is_own_brand", True)
    )

    brand_names: list[str] = []
    own_hosts: set[str] = set()
    for b in brand_rows:
        if b.get("brand_name"):
            brand_names.append(str(b["brand_name"]))
        for a in b.get("brand_aliases") or []:
            if a:
                brand_names.append(str(a))
        h = _normalize_host(b.get("website_url"))
        if h:
            own_hosts.add(h)

    for cand in (
        client.get("woo_store_url"),
        client.get("search_console_site_url"),
        client.get("shopify_store_domain"),
        client.get("shopify_domain"),
    ):
        h = _normalize_host(cand)
        if h:
            own_hosts.add(h)

    rows_by_intent: dict[str, list[dict]] = {"marca": [], "categoria": [], "comparacao": []}
    rows_by_platform: dict[str, list[dict]] = {}
    rows_by_intent_platform: dict[str, dict[str, list[dict]]] = {
        "marca": {},
        "categoria": {},
        "comparacao": {},
    }

    previous_non_brand = []
    for r in valid:
        p = prompt_by_id.get(r.get("prompt_id") or "") or {}
        intent_bucket = classify_prompt_intent(
            p.get("category"),
            p.get("intent"),
            p.get("prompt_text") or "",
            brand_names,
        )
        if r["date"] < start.isoformat():
            if intent_bucket != "marca":
                previous_non_brand.append(r)
            continue
        if r["date"] > today.isoformat():
            continue
        plat = (r.get("platform") or "unknown").lower()
        rows_by_intent[intent_bucket].append(r)
        rows_by_platform.setdefault(plat, []).append(r)
        rows_by_intent_platform[intent_bucket].setdefault(plat, []).append(r)

    by_intent = {
        k: _summarize_geo_bucket(v, own_hosts)
        for k, v in rows_by_intent.items()
    }
    by_intent_and_platform = {
        intent_k: {
            plat: _summarize_geo_bucket(p_rows, own_hosts)
            for plat, p_rows in sorted(plat_map.items())
        }
        for intent_k, plat_map in rows_by_intent_platform.items()
    }

    # Non-brand queries (`categoria` + `comparacao`) drive the check status and score!
    non_brand_rows = rows_by_intent["categoria"] + rows_by_intent["comparacao"]
    non_brand_summary = _summarize_geo_bucket(non_brand_rows, own_hosts)
    overall_summary = _summarize_geo_bucket(current_rows, own_hosts)

    by_platform: dict[str, dict[str, Any]] = {}
    for plat, p_rows in sorted(rows_by_platform.items()):
        p_all = _summarize_geo_bucket(p_rows, own_hosts)
        p_nb = _summarize_geo_bucket(
            [
                r for r in p_rows
                if classify_prompt_intent(
                    (prompt_by_id.get(r.get("prompt_id") or "") or {}).get("category"),
                    (prompt_by_id.get(r.get("prompt_id") or "") or {}).get("intent"),
                    (prompt_by_id.get(r.get("prompt_id") or "") or {}).get("prompt_text") or "",
                    brand_names,
                ) != "marca"
            ],
            own_hosts,
        )
        by_platform[plat] = {
            **p_all,
            "non_brand_total": p_nb["total"],
            "non_brand_mentioned": p_nb["mentioned"],
            "non_brand_appearance_rate": p_nb["appearance_rate"],
            "non_brand_share_of_voice": p_nb["share_of_voice"],
        }

    if non_brand_summary["total"] == 0:
        return _unknown(
            "geo.appearance",
            "Apenas consultas de marca encontradas; faltam consultas sem marca (categoria/comparação) para pontuar geo.appearance.",
            {
                "window_days": 30,
                "brand_presence_info": by_intent["marca"],
                "by_intent": by_intent,
            },
        )

    nb_total = non_brand_summary["total"]
    nb_mentioned = non_brand_summary["mentioned"]
    current = summarize_appearance_period(non_brand_rows, start, today)
    previous = summarize_appearance_period(previous_non_brand, previous_start, start - timedelta(days=1))
    period = current[0]
    nb_rate = period["average"]
    collection_note = f"média de {len(period['rounds'])} coletas; {nb_mentioned}/{nb_total} respostas somadas"

    # Calibrated non-brand thresholds: PASS >= 70%, WARN 30%–70%, FAIL < 30%
    if nb_rate >= 0.70:
        status = "PASS"
    elif nb_rate >= 0.30:
        status = "WARN"
    else:
        status = "FAIL"

    confidence = "HIGH" if nb_total >= 20 else ("MEDIUM" if nb_total >= 8 else "LOW")
    evidence = {
        "window_days": 30,
        "scoring_scope": "non_brand_only (categoria + comparacao)",
        "thresholds": {"pass_min": 0.70, "warn_min": 0.30},
        "valid_responses_total": overall_summary["total"],
        "non_brand_valid_responses": nb_total,
        "non_brand_mentioned_count": nb_mentioned,
        "non_brand_appearance_rate": nb_rate,
        "appearance_period": period,
        "municipal_appearance_period": (
            summarize_appearance_period(municipal_rows, start, today)[0] if municipal_rows else None
        ),
        "previous_appearance_period": previous[0],
        "appearance_trend": compare_appearance_periods(current, previous),
        "non_brand_share_of_voice": non_brand_summary["share_of_voice"],
        "non_brand_top_competitors": non_brand_summary["top_competitors"],
        "brand_presence_info": by_intent["marca"],
        "by_intent": by_intent,
        "by_platform": by_platform,
        "by_intent_and_platform": by_intent_and_platform,
    }

    findings: list[FindingSpec] = []
    if status in ("FAIL", "WARN"):
        pct = round(nb_rate * 100.0, 1)
        sov_pct = (
            round(float(non_brand_summary["share_of_voice"]) * 100.0, 1)
            if non_brand_summary["share_of_voice"] is not None
            else None
        )
        top_comp_str = ", ".join(c["domain"] for c in non_brand_summary["top_competitors"][:3])
        severity = "HIGH" if status == "FAIL" else "MEDIUM"

        if vertical == "clinica":
            summary = (
                f"Presença da clínica em consultas sem marca (categoria/procedimentos nos Jardins, SP) "
                f"em {pct}% ({collection_note}"
                + (f"; Share of Voice {sov_pct}%" if sov_pct is not None else "")
                + ")."
            )
            recommendation = (
                "Estruturar páginas informativas e educativas sobre especialidades, "
                "procedimentos e localização nos Jardins (São Paulo), com revisão "
                "regulatória do CFM obrigatória antes de qualquer publicação."
            )
        elif is_anvisa_regulated_client(client):
            summary = (
                f"Presença em consultas sem marca (categoria e comparação de suplementos/nutrição) em {pct}% "
                f"({collection_note}"
                + (f"; Share of Voice {sov_pct}%" if sov_pct is not None else "")
                + (f"; concorrentes mais citados: {top_comp_str}" if top_comp_str else "")
                + ")."
            )
            recommendation = (
                "Estruturar páginas informativas de categoria, linhas de produtos e comparação de lojas "
                "com especificações técnicas, marcas e entrega (sem alegações de saúde ou efeito), "
                "com revisão regulatória da Anvisa obrigatória antes de qualquer publicação."
            )
        else:
            summary = (
                f"Presença em consultas sem marca (categoria e comparação) em {pct}% "
                f"({collection_note}"
                + (f"; Share of Voice {sov_pct}%" if sov_pct is not None else "")
                + (f"; concorrentes mais citados: {top_comp_str}" if top_comp_str else "")
                + ")."
            )
            recommendation = (
                "Fortalecer páginas citáveis de categoria/comparação, dados estruturados "
                "e menções em fontes terceiras confiáveis para ampliar a participação "
                "em consultas de descoberta sem marca nas IAs."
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


# ── 2. feed.disapprovals (Google Commerce — split online vs local) ────────────

def check_feed_disapprovals(
    client: dict,
    vertical: str,
    today: date,
    snapshot: Optional[dict],
    channel_stats: Optional[dict[str, Any]] = None,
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

    channels = (channel_stats or {}).get("channels") or {}
    has_split = bool((channel_stats or {}).get("has_status_split") and channels)

    if has_split:
        online = channels.get("online") or _empty_channel_bucket()
        local = channels.get("local")
        on_total = int(online["total"])
        on_dis = int(online["disapproved"])
        on_err = int(online["products_with_errors"])
        on_pend = int(online["pending_only"])
        on_app = int(online["approved_only"])
        on_err_rate = round(on_err / on_total, 4) if on_total > 0 else 0.0
        on_dis_rate = round(on_dis / on_total, 4) if on_total > 0 else 0.0

        # Score & primary check status strictly from ONLINE channel
        if on_dis == 0 and on_err == 0:
            status = "PASS"
        elif on_err_rate >= 0.10 or on_dis_rate >= 0.05:
            status = "FAIL"
        else:
            status = "WARN"

        evidence: dict[str, Any] = {
            "snapshot_date": snap_day,
            "scoring_channel": "online",
            "feed_health_score": snapshot.get("feed_health_score"),
            "online": {
                "total_products": on_total,
                "approved_only": on_app,
                "pending_only": on_pend,
                "disapproved_products": on_dis,
                "products_with_errors": on_err,
                "products_with_warnings": int(online["products_with_warnings"]),
                "error_rate": on_err_rate,
                "disapproved_rate": on_dis_rate,
                "top_error_codes": online.get("top_error_codes") or {},
            },
            "local": None,
        }

        findings: list[FindingSpec] = []
        if on_dis > 0 or on_err > 0:
            if on_err_rate >= 0.25 or on_dis_rate >= 0.10:
                on_sev = "CRITICAL"
            elif on_err_rate >= 0.05 or on_dis_rate >= 0.02:
                on_sev = "HIGH"
            else:
                on_sev = "MEDIUM"
            top_codes = ", ".join(list((online.get("top_error_codes") or {}).keys())[:3])
            findings.append(
                FindingSpec(
                    check_id="feed.disapprovals",
                    entity="online",
                    severity=on_sev,
                    owner="NOROLABS_MEDIA",
                    summary=(
                        f"Canal online do Merchant Center com {on_dis} reprovados e "
                        f"{on_err}/{on_total} ({round(on_err_rate * 100, 2)}%) produtos com erro "
                        f"em {snap_day} ({on_app}/{on_total} aprovados)."
                    ),
                    recommendation=(
                        "Corrigir os erros pontuais do feed online"
                        + (f" ({top_codes})" if top_codes else "")
                        + " no Google Merchant Center para recuperar 100% de elegibilidade em Shopping e PMax."
                    ),
                    evidence={"check_id": "feed.disapprovals", "channel": "online", **evidence["online"]},
                    confidence="HIGH",
                )
            )

        if local and int(local["total"]) > 0:
            loc_total = int(local["total"])
            loc_dis = int(local["disapproved"])
            loc_err = int(local["products_with_errors"])
            loc_pend = int(local["pending_only"])
            loc_app = int(local["approved_only"])
            loc_blocked = max(loc_err, loc_dis + loc_pend)
            loc_err_rate = round(loc_blocked / loc_total, 4)
            evidence["local"] = {
                "total_products": loc_total,
                "approved_only": loc_app,
                "pending_only": loc_pend,
                "disapproved_products": loc_dis,
                "products_with_errors": loc_err,
                "products_blocked_or_pending": loc_blocked,
                "products_with_warnings": int(local["products_with_warnings"]),
                "error_rate": loc_err_rate,
                "top_error_codes": local.get("top_error_codes") or {},
                "root_cause": "store_code / inventário local não verificado",
            }
            if loc_blocked > 0:
                loc_codes = ", ".join(list((local.get("top_error_codes") or {}).keys())[:3])
                loc_sev = "HIGH" if loc_err_rate >= 0.50 else "MEDIUM"
                findings.append(
                    FindingSpec(
                        check_id="feed.disapprovals",
                        entity="local",
                        severity=loc_sev,
                        owner="ECOMMERCE_PLATFORM",
                        summary=(
                            f"Canal local do Merchant Center com {loc_blocked}/{loc_total} "
                            f"({round(loc_err_rate * 100, 1)}%) produtos bloqueados/pendentes "
                            f"por ausência de store_code e verificação de inventário local"
                            + (f" ({loc_codes})" if loc_codes else "")
                            + "."
                        ),
                        recommendation=(
                            "Configurar o store_code vinculado ao Google Business Profile e concluir a "
                            "verificação do inventário local (Local Inventory Ads), ou desativar o "
                            "envio do canal local caso a operação não utilize anúncios de loja física."
                        ),
                        evidence={"check_id": "feed.disapprovals", "channel": "local", **evidence["local"]},
                        confidence="HIGH",
                    )
                )

        return _make_result(
            "feed.disapprovals",
            status,
            confidence="HIGH",
            sample_coverage=1.0 if on_total > 0 else 0.0,
            evidence=evidence,
            findings=findings,
        )

    # Fallback when per-product status rows aren't available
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
    status = "PASS" if (dis_int == 0 and err_int == 0) else ("FAIL" if (dis_int > 0 or err_pct >= 0.10) else "WARN")
    evidence = {
        "snapshot_date": snap_day,
        "scoring_channel": "combined_fallback",
        "total_products": total_int,
        "disapproved_products": dis_int,
        "products_with_errors": err_int,
        "error_rate": err_pct,
    }
    findings = []
    if status in ("FAIL", "WARN"):
        findings.append(
            FindingSpec(
                check_id="feed.disapprovals",
                entity="online",
                severity="CRITICAL" if err_pct >= 0.25 else "HIGH",
                owner="NOROLABS_MEDIA",
                summary=f"Feed do Merchant Center com {dis_int} reprovados e {err_int}/{total_int} com erro em {snap_day}.",
                recommendation="Revisar erros no Merchant Center e sincronizar status por canal.",
                evidence={"check_id": "feed.disapprovals", **evidence},
                confidence="MEDIUM",
            )
        )
    return _make_result(
        "feed.disapprovals",
        status,
        confidence="MEDIUM",
        sample_coverage=1.0 if total_int > 0 else 0.0,
        evidence=evidence,
        findings=findings,
    )


# ── 3. feed.attributes (Google Commerce — GTIN split online vs local) ─────────

def check_feed_attributes(
    client: dict,
    vertical: str,
    today: date,
    snapshot: Optional[dict],
    channel_stats: Optional[dict[str, Any]],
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
    if not channel_stats or not channel_stats.get("sampled"):
        return _unknown(
            "feed.attributes",
            f"Sem produtos sincronizados em merchant_products para {snap_day}.",
            {"snapshot_date": snap_day},
        )

    channels = channel_stats.get("channels") or {}
    online = channels.get("online") or _empty_channel_bucket()
    local = channels.get("local")

    sampled_total = int(channel_stats["sampled"])
    total_products = int(snapshot.get("total_products") or sampled_total)
    total_missing_gtin = sum(int(b["missing_gtin"]) for b in channels.values())
    total_missing_gtin_pct = round(total_missing_gtin / sampled_total, 4) if sampled_total else 0.0

    on_total = int(online["total"])
    on_miss_gtin = int(online["missing_gtin"])
    on_miss_brand = int(online["missing_brand"])
    on_miss_gtin_pct = round(on_miss_gtin / on_total, 4) if on_total > 0 else 0.0
    on_miss_brand_pct = round(on_miss_brand / on_total, 4) if on_total > 0 else 0.0

    # Status & primary severity strictly from ONLINE channel
    if on_total == 0:
        return _unknown("feed.attributes", "Nenhum produto encontrado no canal online.", {"snapshot_date": snap_day})

    if on_miss_gtin_pct >= 0.20 or on_miss_brand_pct >= 0.20:
        status = "FAIL"
    elif on_miss_gtin_pct > 0.05 or on_miss_brand_pct > 0.05:
        status = "WARN"
    else:
        status = "PASS"

    local_ev = None
    if local and int(local["total"]) > 0:
        loc_total = int(local["total"])
        loc_miss_gtin = int(local["missing_gtin"])
        local_ev = {
            "sampled_products": loc_total,
            "missing_gtin": loc_miss_gtin,
            "missing_gtin_pct": round(loc_miss_gtin / loc_total, 4),
            "share_of_total_missing_gtin": round(loc_miss_gtin / total_missing_gtin, 4) if total_missing_gtin else 0.0,
            "missing_brand": int(local["missing_brand"]),
        }

    evidence = {
        "snapshot_date": snap_day,
        "scoring_channel": "online",
        "overall": {
            "sampled_products": sampled_total,
            "total_products": total_products,
            "missing_gtin": total_missing_gtin,
            "missing_gtin_pct": total_missing_gtin_pct,
        },
        "online": {
            "sampled_products": on_total,
            "missing_gtin": on_miss_gtin,
            "missing_gtin_pct": on_miss_gtin_pct,
            "share_of_total_missing_gtin": round(on_miss_gtin / total_missing_gtin, 4) if total_missing_gtin else 0.0,
            "missing_brand": on_miss_brand,
            "missing_brand_pct": on_miss_brand_pct,
        },
        "local": local_ev,
    }

    findings: list[FindingSpec] = []
    if on_miss_gtin_pct > 0.05:
        findings.append(
            FindingSpec(
                check_id="feed.attributes",
                entity="gtin_online",
                severity="HIGH" if on_miss_gtin_pct >= 0.20 else "MEDIUM",
                owner="ECOMMERCE_PLATFORM",
                summary=(
                    f"Canal online: {round(on_miss_gtin_pct * 100, 1)}% ({on_miss_gtin}/{on_total} produtos) "
                    f"está sem GTIN no Merchant Center."
                ),
                recommendation=(
                    "Preencher o GTIN (EAN/código de barras) nos SKUs do feed online via cadastro "
                    "na plataforma e-commerce ou feed complementar para elevar elegibilidade em Shopping, PMax e IAs."
                ),
                evidence={"check_id": "feed.attributes", "channel": "online", **evidence["online"]},
                confidence="HIGH",
            )
        )

    if local_ev and local_ev["missing_gtin_pct"] > 0.05:
        findings.append(
            FindingSpec(
                check_id="feed.attributes",
                entity="gtin_local",
                severity="MEDIUM",
                owner="ECOMMERCE_PLATFORM",
                summary=(
                    f"Canal local: {round(local_ev['missing_gtin_pct'] * 100, 1)}% "
                    f"({local_ev['missing_gtin']}/{local_ev['sampled_products']} produtos) "
                    f"está sem GTIN no feed local (associado ao inventário sem store_code verificado)."
                ),
                recommendation=(
                    "Propagar os GTINs para o feed de inventário local após regularizar o store_code "
                    "da loja física, ou desativar o canal local se não houver operação de Local Inventory Ads."
                ),
                evidence={"check_id": "feed.attributes", "channel": "local", **local_ev},
                confidence="HIGH",
            )
        )

    if on_miss_brand_pct > 0.05:
        findings.append(
            FindingSpec(
                check_id="feed.attributes",
                entity="brand_online",
                severity="MEDIUM",
                owner="ECOMMERCE_PLATFORM",
                summary=(
                    f"Canal online: {round(on_miss_brand_pct * 100, 1)}% "
                    f"({on_miss_brand}/{on_total} produtos) está sem atributo brand."
                ),
                recommendation="Preencher o atributo brand nos produtos do canal online.",
                evidence={"check_id": "feed.attributes", "channel": "online", **evidence["online"]},
                confidence="HIGH",
            )
        )

    sample_cov = round(min(1.0, sampled_total / max(1, total_products)), 4)
    return _make_result(
        "feed.attributes",
        status,
        confidence="HIGH",
        sample_coverage=sample_cov,
        evidence=evidence,
        findings=findings,
    )


# ── 4. feed.custom_labels (Google Commerce — split online vs local) ──────────

def check_feed_custom_labels(
    client: dict,
    vertical: str,
    today: date,
    snapshot: Optional[dict],
    channel_stats: Optional[dict[str, Any]],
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
    if not channel_stats or not channel_stats.get("sampled"):
        return _unknown(
            "feed.custom_labels",
            f"Sem produtos sincronizados em merchant_products para {snap_day}.",
            {"snapshot_date": snap_day},
        )

    channels = channel_stats.get("channels") or {}
    online = channels.get("online") or _empty_channel_bucket()
    local = channels.get("local")
    on_total = int(online["total"])
    if on_total == 0:
        return _unknown("feed.custom_labels", "Nenhum produto encontrado no canal online.", {"snapshot_date": snap_day})

    on_with_lbl = int(online["with_custom_label"])
    on_pct = round(on_with_lbl / on_total, 4)

    # Status & primary severity strictly from ONLINE channel
    if on_pct < 0.10:
        status = "FAIL"
    elif on_pct < 0.50:
        status = "WARN"
    else:
        status = "PASS"

    local_ev = None
    if local and int(local["total"]) > 0:
        loc_total = int(local["total"])
        loc_with = int(local["with_custom_label"])
        local_ev = {
            "sampled_products": loc_total,
            "products_with_custom_labels": loc_with,
            "custom_labels_pct": round(loc_with / loc_total, 4),
        }

    evidence = {
        "snapshot_date": snap_day,
        "scoring_channel": "online",
        "online": {
            "sampled_products": on_total,
            "products_with_custom_labels": on_with_lbl,
            "custom_labels_pct": on_pct,
        },
        "local": local_ev,
    }

    findings: list[FindingSpec] = []
    if on_pct < 0.50:
        findings.append(
            FindingSpec(
                check_id="feed.custom_labels",
                entity="online",
                severity="HIGH" if on_pct < 0.10 else "MEDIUM",
                owner="NOROLABS_MEDIA",
                summary=(
                    f"Canal online: apenas {round(on_pct * 100, 1)}% ({on_with_lbl}/{on_total} produtos) "
                    f"possui custom_label_0..2 configurado no Merchant Center."
                ),
                recommendation=(
                    "Criar regras de feed complementar no canal online para preencher custom_label_0..2 "
                    "(curva ABC / mais vendidos, faixa de preço e disponibilidade) para segmentação em PMax."
                ),
                evidence={"check_id": "feed.custom_labels", "channel": "online", **evidence["online"]},
                confidence="HIGH",
            )
        )

    if local_ev and local_ev["custom_labels_pct"] < 0.50:
        findings.append(
            FindingSpec(
                check_id="feed.custom_labels",
                entity="local",
                severity="LOW",
                owner="NOROLABS_MEDIA",
                summary=(
                    f"Canal local: {round(local_ev['custom_labels_pct'] * 100, 1)}% "
                    f"({local_ev['products_with_custom_labels']}/{local_ev['sampled_products']} produtos) "
                    f"possui custom_label_0..2 (dependente da regularização do store_code/inventário local)."
                ),
                recommendation=(
                    "Aplicar custom_label_0..2 também no feed local caso o canal de loja física "
                    "seja ativado após a configuração de store_code."
                ),
                evidence={"check_id": "feed.custom_labels", "channel": "local", **local_ev},
                confidence="HIGH",
            )
        )

    sampled_total = int(channel_stats["sampled"])
    total_products = int(snapshot.get("total_products") or sampled_total)
    sample_cov = round(min(1.0, sampled_total / max(1, total_products)), 4)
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
    duplicate_product_urls: list[dict[str, Any]] = []

    for idx_u, url in enumerate(dict.fromkeys(products)):
        if len(sampled_urls) >= 3:
            break
        if idx_u > 0:
            time.sleep(0.8)
        html = schema_auditor._fetch_page(url)
        if html is None:
            # Gentle retry once in case of transient storefront rate limiting (HTTP 429)
            time.sleep(1.5)
            html = schema_auditor._fetch_page(url)
        if html is None:
            continue
        sampled_urls.append(url)
        documents = schema_auditor._extract_schemas(html)
        nodes = [
            node
            for doc in documents
            for node in [doc, *(doc["@graph"] if isinstance(doc.get("@graph"), list) else [])]
            if isinstance(node, dict)
        ]
        product_nodes = [
            node
            for node in nodes
            if node.get("@type") == "Product"
            or (isinstance(node.get("@type"), list) and "Product" in node.get("@type"))
        ]
        is_valid = False
        for node in product_nodes:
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

        if len(product_nodes) > 1:
            ids = [str(n.get("@id") or "").strip() for n in product_nodes if n.get("@id")]
            has_judgeme = bool(
                re.search(r"judge\.me|jdgm", html, re.IGNORECASE)
                or any("judge" in str(n).lower() for n in product_nodes)
            )
            duplicate_product_urls.append({
                "url": url,
                "product_nodes_count": len(product_nodes),
                "distinct_ids": sorted(set(ids)),
                "has_judgeme_marker": has_judgeme,
            })

    if not sampled_urls:
        return _unknown(
            "schema.product",
            "Nenhuma página de produto verificável encontrada na amostra do sitemap.",
            {"domain": domain, "sitemaps_checked": len(visited)},
        )

    valid = len(valid_urls)
    sampled = len(sampled_urls)
    has_duplicates = len(duplicate_product_urls) > 0
    if valid == 0:
        status = "FAIL"
    elif valid < sampled or has_duplicates:
        status = "WARN"
    else:
        status = "PASS"

    evidence = {
        "domain": domain,
        "sampled_count": sampled,
        "valid_count": valid,
        "valid_urls": valid_urls,
        "invalid_urls": invalid_urls,
        "duplicate_product_count": len(duplicate_product_urls),
        "duplicate_product_urls": duplicate_product_urls,
    }

    findings: list[FindingSpec] = []
    if valid < sampled:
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

    if has_duplicates:
        has_jm = any(d.get("has_judgeme_marker") for d in duplicate_product_urls)
        source_hint = " App Judge.me presente na página em parte da amostra." if has_jm else ""
        findings.append(
            FindingSpec(
                check_id="schema.product",
                entity="duplicate_jsonld",
                severity="MEDIUM",
                owner="DEVELOPER",
                summary=(
                    f"JSON-LD `@type: Product` duplicado/conflitante em {len(duplicate_product_urls)}/{sampled} "
                    f"páginas de produto amostradas em {domain}.{source_hint}"
                ),
                recommendation=(
                    "Consolidar os blocos JSON-LD em um único `@type: Product` canônico por página "
                    "após verificar a origem de cada bloco. Revisar `@id`, `offers`, "
                    "`gtin`/`sku` e `aggregateRating`."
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
        "desktop_tbt_ms": ((desk.get("metrics") or {}).get("tbt") or {}).get("value"),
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

def _check_gbp(
    slug: str, vertical: str, today: date, *, reviews: bool, credentials: tuple[str, str] | None = None,
) -> CheckResult:
    check_id = "rep.reviews" if reviews else "local.gbp_complete"
    if not reviews and vertical != "clinica" and slug != "norolabs" and not credentials:
        return _na(check_id)

    prefix = "PRESENCE_GBP_" + slug.upper().replace("-", "_")
    location, access_token = credentials or (os.getenv(prefix + "_LOCATION"), os.getenv(prefix + "_TOKEN"))
    if not location or not access_token:
        reason = (
            "acesso ao Perfil da Empresa pendente (avaliações)."
            if reviews
            else "acesso ao Perfil da Empresa pendente"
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
    purchases = int(summary.get("purchases")) if summary.get("purchases") is not None else None
    revenue = float(summary.get("revenue") or 0.0)
    evidence = {
        "ga4_property_id": prop,
        "window_days": 28,
        "window_start": (res.get("period") or {}).get("start"),
        "window_end": (res.get("period") or {}).get("end"),
        "ai_sessions": sessions,
        "ai_conversions": conversions,
        "ai_purchases": purchases,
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


def check_bing_indexing(domain: Optional[str]) -> CheckResult:
    check_id = "geo.bing_indexing"
    if not domain:
        return _unknown(check_id, "Domínio público indisponível.")
    evidence = bing_index_evidence(domain)
    indexed = evidence.get("webmaster_indexed_pages")
    if indexed is not None and indexed > 0:
        return _make_result(check_id, "PASS", confidence="HIGH", evidence={
            **evidence, "reason": "O Bing Webmaster registrou páginas do site no índice.",
        })
    if evidence["public_match"]:
        return _make_result(check_id, "PASS", confidence="MEDIUM", evidence={
            **evidence, "reason": "O domínio apareceu em um resultado orgânico da busca pública do Bing.",
        })
    if indexed == 0:
        return _make_result(check_id, "WARN", confidence="MEDIUM", evidence={
            **evidence, "reason": "A última medição disponível do Bing Webmaster registrou zero páginas no índice.",
        })
    return _unknown(check_id, "A busca pública não confirmou a presença no índice.", evidence)


def check_citable_content(domain: Optional[str], *, allow_ai: bool = False) -> CheckResult:
    check_id = "geo.citable_content"
    if not domain:
        return _unknown(check_id, "Domínio público indisponível.")
    pages, pairs = citable_content_sample(domain, include_answer_pairs=allow_ai)
    if not pages:
        return _unknown(check_id, "A amostra de páginas públicas não pôde ser lida.")
    answers = sum(page["direct_answer_candidates"] for page in pages)
    tables = sum(page["structured_tables"] for page in pages)
    status = "PASS" if answers or tables else "WARN"
    reason = ("Sinais estruturais de conteúdo citável encontrados na amostra."
              if status == "PASS" else "A amostra não mostrou respostas diretas ou tabelas estruturadas.")
    evidence = {
        "reason": reason, "method": "html_structural_sample", "sampled_pages": pages,
        "direct_answer_candidates": answers, "structured_tables": tables,
    }
    if pairs:
        confirmed = validate_answers_with_ai(pairs)
        evidence.update(ai_answers_reviewed=len(pairs) if confirmed is not None else 0, ai_answers_confirmed=confirmed)
    findings = [] if status == "PASS" else [
        FindingSpec(
            check_id=check_id, entity="public_pages", severity="MEDIUM", owner="NOROLABS_SEO",
            summary=reason,
            recommendation="Revisar os títulos e preparar respostas factuais breves, com fontes públicas e revisão editorial.",
            evidence={"sampled_pages_count": len(pages)}, confidence="LOW",
        )
    ]
    return _make_result(check_id, status, confidence="LOW", evidence=evidence, findings=findings)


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

    mc_snapshot: Optional[dict] = None
    mc_channel_stats: Optional[dict[str, Any]] = None
    if vertical == "ecommerce" and client.get("merchant_center_id"):
        try:
            mc_snapshot = merchant_center.get_latest_snapshot(client["id"])
            if mc_snapshot and mc_snapshot.get("snapshot_date"):
                snap_day = mc_snapshot["snapshot_date"]
                if date.fromisoformat(snap_day) >= today - timedelta(days=7):
                    mc_channel_stats = load_merchant_channel_stats(sb, client["id"], snap_day)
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

    try:
        gbp_credentials = worker_credentials(sb, str(client["id"]))
    except Exception as exc:
        logger.warning("noro_presence: business profile access unavailable (%s)", type(exc).__name__)
        gbp_credentials = None

    return [
        _safe("geo.appearance", lambda: check_geo_appearance(sb, client, vertical, today)),
        _safe("geo.bing_indexing", lambda: check_bing_indexing(domain)),
        _safe("geo.citable_content", lambda: check_citable_content(
            domain,
            allow_ai=(os.getenv("PRESENCE_CITABLE_AI_ENABLED") == "true"
                      and vertical != "clinica" and not is_anvisa_regulated_client(client)),
        )),
        _safe("feed.disapprovals", lambda: check_feed_disapprovals(client, vertical, today, mc_snapshot, mc_channel_stats)),
        _safe("feed.attributes", lambda: check_feed_attributes(client, vertical, today, mc_snapshot, mc_channel_stats)),
        _safe("feed.custom_labels", lambda: check_feed_custom_labels(client, vertical, today, mc_snapshot, mc_channel_stats)),
        _safe("schema.product", lambda: check_schema_product(domain, vertical)),
        _safe("schema.local", lambda: check_schema_local(domain, vertical)),
        _safe("access.robots", lambda: check_access_robots(domain)),
        _safe("perf.cwv", lambda: check_perf_cwv(sb, client, domain, today, run_live=run_cwv_live)),
        _safe("local.gbp_complete", lambda: _check_gbp(slug, vertical, today, reviews=False, credentials=gbp_credentials)),
        _safe("rep.reviews", lambda: _check_gbp(slug, vertical, today, reviews=True, credentials=gbp_credentials)),
        _safe("track.ai_sources", lambda: check_track_ai_sources(client, today)),
        _safe("search_console.health", lambda: check_search_console_health(sb, client, today)),
    ]

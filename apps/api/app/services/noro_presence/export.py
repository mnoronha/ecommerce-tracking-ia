"""Agency-only actionable CSV & XLSX exports for AI Presence (zero PII).

Generates three structured datasets for a client:
  (a) `missing_gtin`     — online-channel Merchant Center products without GTIN
                           (titulo, sku, handle, offer_id, link)
  (b) `merchant_errors`  — online-channel items disapproved / with active error issues
                           in Merchant Center + reasons
  (c) `schema_invalid`   — tested product pages without valid Product/Offer JSON-LD

Pure stdlib OOXML `.xlsx` writer (`zipfile` + XML) — zero external dependencies,
multi-sheet workbook compatible with Excel, Google Sheets, and LibreOffice.
"""
from __future__ import annotations

import csv
import io
import re
import zipfile
from typing import Any, Optional
from urllib.parse import urlparse
from xml.sax.saxutils import escape

_PAGE_SIZE = 1000
_MAX_PAGES = 50  # hard cap: 50,000 rows
_DISAPPROVED_STATUSES = frozenset({"disapproved", "demoted"})
_ERROR_SEVERITIES = frozenset({"error", "critical", "disapproved"})
_FORMULA_PREFIXES = ("=", "+", "@", "\t", "\r")
_INVALID_XML_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def extract_product_handle(link: Optional[str]) -> str:
    """Extract Shopify/e-commerce product handle from URL path (`/products/<handle>`)."""
    if not link:
        return ""
    try:
        path = (urlparse(str(link)).path or "").strip("/")
    except Exception:
        return ""
    if not path:
        return ""
    parts = [p for p in path.split("/") if p]
    for idx, seg in enumerate(parts):
        if seg.lower() in ("products", "produto", "produtos", "p") and idx + 1 < len(parts):
            return parts[idx + 1]
    return parts[-1]


def _sanitize_cell(val: Any) -> str:
    if val is None:
        return ""
    s = _INVALID_XML_CTRL_RE.sub("", str(val)).strip()
    if s and s[0] in _FORMULA_PREFIXES:
        s = "'" + s
    return s


def _fetch_all_paginated(query_factory, *, page_size: int = _PAGE_SIZE, max_pages: int = _MAX_PAGES) -> list[dict]:
    """Fetch all rows beyond PostgREST's 1,000-row default limit using `.range()`."""
    out: list[dict] = []
    for page in range(max_pages):
        start = page * page_size
        end = start + page_size - 1
        res = query_factory().range(start, end).execute()
        rows = (res.data if res and isinstance(res.data, list) else None) or []
        out.extend(rows)
        if len(rows) < page_size:
            break
    return out


def _latest_merchant_snapshot_date(sb, client_uuid: str) -> Optional[str]:
    rows = (
        sb.table("merchant_products")
        .select("snapshot_date")
        .eq("client_id", client_uuid)
        .order("snapshot_date", desc=True)
        .limit(1)
        .execute()
    ).data or []
    return str(rows[0]["snapshot_date"]) if rows and rows[0].get("snapshot_date") else None


def _build_missing_gtin_rows(sb, client_uuid: str, snapshot_date: Optional[str]) -> list[list[str]]:
    if not snapshot_date:
        return []

    def _q():
        return (
            sb.table("merchant_products")
            .select("offer_id,title,mpn,link,gtin,channel")
            .eq("client_id", client_uuid)
            .eq("snapshot_date", snapshot_date)
            .ilike("channel", "online")
            .order("offer_id")
        )

    rows = _fetch_all_paginated(_q)
    out: list[list[str]] = []
    seen_offers: set[str] = set()
    for r in rows:
        gtin = (r.get("gtin") or "").strip()
        if gtin:
            continue
        offer_id = str(r.get("offer_id") or "").strip()
        if offer_id and offer_id in seen_offers:
            continue
        if offer_id:
            seen_offers.add(offer_id)
        link = str(r.get("link") or "").strip()
        sku = str(r.get("mpn") or offer_id).strip()
        handle = extract_product_handle(link)
        title = str(r.get("title") or "").strip()
        out.append([title, sku, handle, offer_id, link])
    return out


def _build_merchant_error_rows(sb, client_uuid: str, snapshot_date: Optional[str]) -> list[list[str]]:
    if not snapshot_date:
        return []

    # 1. Load disapproved/demoted statuses for latest snapshot
    statuses = _fetch_all_paginated(
        lambda: (
            sb.table("merchant_product_statuses")
            .select("product_id,destination,approval_status")
            .eq("client_id", client_uuid)
            .eq("snapshot_date", snapshot_date)
        )
    )
    disapproved_by_pid: dict[str, dict[str, Any]] = {}
    for st in statuses:
        appr = (st.get("approval_status") or "").strip().lower()
        if appr not in _DISAPPROVED_STATUSES:
            continue
        pid = str(st.get("product_id") or "").strip()
        if not pid:
            continue
        bucket = disapproved_by_pid.setdefault(pid, {"statuses": set(), "destinations": set()})
        bucket["statuses"].add(appr)
        if st.get("destination"):
            bucket["destinations"].add(str(st["destination"]).strip())

    # 2. Load unresolved error/critical/disapproved issues for latest snapshot
    issues = _fetch_all_paginated(
        lambda: (
            sb.table("merchant_product_issues")
            .select("product_id,code,severity,description,attribute_name,destination,is_resolved")
            .eq("client_id", client_uuid)
            .eq("snapshot_date", snapshot_date)
        )
    )
    issues_by_pid: dict[str, dict[str, Any]] = {}
    for iss in issues:
        if iss.get("is_resolved") is True:
            continue
        sev = (iss.get("severity") or "").strip().lower()
        if sev not in _ERROR_SEVERITIES:
            continue
        pid = str(iss.get("product_id") or "").strip()
        if not pid:
            continue
        bucket = issues_by_pid.setdefault(
            pid, {"codes": set(), "reasons": set(), "destinations": set()}
        )
        code = str(iss.get("code") or "").strip()
        desc = str(iss.get("description") or "").strip()
        attr = str(iss.get("attribute_name") or "").strip()
        if code:
            bucket["codes"].add(code)
        reason_text = desc or code
        if reason_text and attr:
            reason_text = f"{reason_text} ({attr})"
        if reason_text:
            bucket["reasons"].add(reason_text)
        if iss.get("destination"):
            bucket["destinations"].add(str(iss["destination"]).strip())

    affected_pids = set(disapproved_by_pid.keys()) | set(issues_by_pid.keys())
    if not affected_pids:
        return []

    # 3. Filter strictly to online-channel products from merchant_products
    online_products = _fetch_all_paginated(
        lambda: (
            sb.table("merchant_products")
            .select("product_id,offer_id,title,mpn,link,channel")
            .eq("client_id", client_uuid)
            .eq("snapshot_date", snapshot_date)
            .ilike("channel", "online")
            .order("offer_id")
        )
    )

    out: list[list[str]] = []
    for prod in online_products:
        pid = str(prod.get("product_id") or "").strip()
        if pid not in affected_pids:
            continue
        dis = disapproved_by_pid.get(pid) or {"statuses": set(), "destinations": set()}
        iss = issues_by_pid.get(pid) or {"codes": set(), "reasons": set(), "destinations": set()}

        offer_id = str(prod.get("offer_id") or "").strip()
        sku = str(prod.get("mpn") or offer_id).strip()
        link = str(prod.get("link") or "").strip()
        handle = extract_product_handle(link)
        title = str(prod.get("title") or "").strip()

        status_label = ", ".join(sorted(dis["statuses"])) if dis["statuses"] else "error_issue"
        dests = ", ".join(sorted(dis["destinations"] | iss["destinations"]))
        codes = ", ".join(sorted(iss["codes"]))
        reasons = "; ".join(sorted(iss["reasons"])) or "Reprovado no Merchant Center (sem detalhe adicional)"
        out.append([title, sku, handle, offer_id, status_label, dests, codes, reasons, link])

    return out


def _build_schema_invalid_rows(sb, client_uuid: str) -> tuple[list[list[str]], dict[str, int]]:
    audits = (
        sb.table("presence_audits")
        .select("id,finished_at")
        .eq("client_id", client_uuid)
        .eq("status", "done")
        .order("finished_at", desc=True)
        .limit(1)
        .execute()
    ).data or []
    if not audits:
        return [], {"sampled_count": 0, "valid_count": 0, "invalid_count": 0}

    audit = audits[0]
    audit_date = str(audit.get("finished_at") or "")[:10]
    checks = (
        sb.table("presence_checks")
        .select("status,evidence_snapshot,fetched_at")
        .eq("audit_id", audit["id"])
        .eq("check_id", "schema.product")
        .limit(1)
        .execute()
    ).data or []
    if not checks:
        return [], {"sampled_count": 0, "valid_count": 0, "invalid_count": 0}

    chk = checks[0]
    ev = chk.get("evidence_snapshot") or {}
    invalid_urls = [str(u or "").strip() for u in (ev.get("invalid_urls") or []) if str(u or "").strip()]
    invalid_cnt = len(invalid_urls)
    sampled_count = int(ev.get("sampled_count") or invalid_cnt)
    valid_count = int(ev.get("valid_count") if ev.get("valid_count") is not None else max(0, sampled_count - invalid_cnt))
    inv_word = "inválida" if invalid_cnt == 1 else "inválidas"
    val_word = "válida" if valid_count == 1 else "válidas"
    sample_label = f"{invalid_cnt} {inv_word} de {sampled_count} testadas ({valid_count} {val_word})"

    url_reasons = ev.get("invalid_reasons") if isinstance(ev.get("invalid_reasons"), dict) else {}
    default_reason = (
        "Schema Product/Offer ausente ou incompleto na página testada "
        "(sem marcação estruturada de preço/disponibilidade legível por Google e IAs)"
    )

    out: list[list[str]] = []
    for url in invalid_urls:
        reason = str(url_reasons.get(url) or default_reason)
        out.append([
            url,
            extract_product_handle(url),
            "INVALID",
            sample_label,
            reason,
            audit_date or str(chk.get("fetched_at") or "")[:10],
        ])
    return out, {
        "sampled_count": sampled_count,
        "valid_count": valid_count,
        "invalid_count": invalid_cnt,
    }


EXPORT_HEADERS: dict[str, list[str]] = {
    "missing_gtin": ["titulo", "sku", "handle", "offer_id", "link"],
    "merchant_errors": [
        "titulo",
        "sku",
        "handle",
        "offer_id",
        "status_aprovacao",
        "destinos_afetados",
        "codigos_erro",
        "motivo",
        "link",
    ],
    "schema_invalid": ["url", "handle", "status", "amostra_testada", "motivo", "data_auditoria"],
}

EXPORT_SHEET_NAMES: dict[str, str] = {
    "missing_gtin": "Sem GTIN Online",
    "merchant_errors": "Erros Merchant Online",
    "schema_invalid": "Schema Product Invalido",
}


def build_presence_export_datasets(sb, client: dict) -> dict[str, Any]:
    """Assemble all 3 actionable AI Presence export tables for a client (zero PII)."""
    client_uuid = str(client["id"])
    snapshot_date = _latest_merchant_snapshot_date(sb, client_uuid)

    missing_gtin = _build_missing_gtin_rows(sb, client_uuid, snapshot_date)
    merchant_errors = _build_merchant_error_rows(sb, client_uuid, snapshot_date)
    schema_invalid, schema_sample = _build_schema_invalid_rows(sb, client_uuid)

    return {
        "snapshot_date": snapshot_date,
        "schema_sample": schema_sample,
        "datasets": {
            "missing_gtin": {
                "sheet_name": EXPORT_SHEET_NAMES["missing_gtin"],
                "headers": EXPORT_HEADERS["missing_gtin"],
                "rows": missing_gtin,
            },
            "merchant_errors": {
                "sheet_name": EXPORT_SHEET_NAMES["merchant_errors"],
                "headers": EXPORT_HEADERS["merchant_errors"],
                "rows": merchant_errors,
            },
            "schema_invalid": {
                "sheet_name": EXPORT_SHEET_NAMES["schema_invalid"],
                "headers": EXPORT_HEADERS["schema_invalid"],
                "rows": schema_invalid,
            },
        },
        "counts": {
            "missing_gtin": len(missing_gtin),
            "merchant_errors": len(merchant_errors),
            "schema_invalid": len(schema_invalid),
            "total": len(missing_gtin) + len(merchant_errors) + len(schema_invalid),
        },
    }


def render_csv_bytes(headers: list[str], rows: list[list[Any]]) -> bytes:
    """Render UTF-8 BOM CSV bytes so Excel on Windows preserves Portuguese accents."""
    buf = io.StringIO()
    writer_csv = csv.writer(buf, lineterminator="\r\n")
    writer_csv.writerow([_sanitize_cell(h) for h in headers])
    for row in rows:
        writer_csv.writerow([_sanitize_cell(cell) for cell in row])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def _col_letter(idx_1based: int) -> str:
    chars = []
    n = idx_1based
    while n > 0:
        n, rem = divmod(n - 1, 26)
        chars.append(chr(65 + rem))
    return "".join(reversed(chars))


def _build_worksheet_xml(headers: list[str], rows: list[list[Any]]) -> str:
    all_rows = [headers] + list(rows)
    row_xml_parts: list[str] = []
    for r_idx, row in enumerate(all_rows, start=1):
        style_attr = ' s="1"' if r_idx == 1 else ""
        cells: list[str] = []
        for c_idx, raw_val in enumerate(row, start=1):
            ref = f"{_col_letter(c_idx)}{r_idx}"
            text = escape(_sanitize_cell(raw_val))
            cells.append(f'<c r="{ref}" t="inlineStr"{style_attr}><is><t xml:space="preserve">{text}</t></is></c>')
        row_xml_parts.append(f'<row r="{r_idx}">{"".join(cells)}</row>')

    last_col = _col_letter(max(1, len(headers)))
    last_row = max(1, len(all_rows))
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<sheetViews><sheetView workbookViewId=\"0\">"
        '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
        "</sheetView></sheetViews>"
        f'<sheetData>{"".join(row_xml_parts)}</sheetData>'
        f'<autoFilter ref="A1:{last_col}{last_row}"/>'
        "</worksheet>"
    )


def render_xlsx_bytes(sheets: list[tuple[str, list[str], list[list[Any]]]]) -> bytes:
    """Build a valid multi-sheet OOXML `.xlsx` workbook using only Python stdlib."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        content_types_overrides = [
            '<Override PartName="/xl/workbook.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
            '<Override PartName="/xl/styles.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>',
        ]
        wb_sheets_xml: list[str] = []
        wb_rels_xml: list[str] = [
            '<Relationship Id="rIdStyles" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
            'Target="styles.xml"/>'
        ]

        for idx, (raw_name, headers, rows) in enumerate(sheets, start=1):
            safe_name = escape(re.sub(r"[\[\]:*?/\\]", " ", raw_name).strip()[:31] or f"Sheet{idx}")
            sheet_path = f"xl/worksheets/sheet{idx}.xml"
            content_types_overrides.append(
                f'<Override PartName="/{sheet_path}" '
                'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            )
            wb_sheets_xml.append(f'<sheet name="{safe_name}" sheetId="{idx}" r:id="rId{idx}"/>')
            wb_rels_xml.append(
                f'<Relationship Id="rId{idx}" '
                'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
                f'Target="worksheets/sheet{idx}.xml"/>'
            )
            zf.writestr(sheet_path, _build_worksheet_xml(headers, rows).encode("utf-8"))

        zf.writestr(
            "[Content_Types].xml",
            (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                '<Default Extension="xml" ContentType="application/xml"/>'
                + "".join(content_types_overrides)
                + "</Types>"
            ).encode("utf-8"),
        )
        zf.writestr(
            "_rels/.rels",
            (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" '
                'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
                'Target="xl/workbook.xml"/>'
                "</Relationships>"
            ).encode("utf-8"),
        )
        zf.writestr(
            "xl/workbook.xml",
            (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                f'<sheets>{"".join(wb_sheets_xml)}</sheets>'
                "</workbook>"
            ).encode("utf-8"),
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                + "".join(wb_rels_xml)
                + "</Relationships>"
            ).encode("utf-8"),
        )
        zf.writestr(
            "xl/styles.xml",
            (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                '<fonts count="2">'
                '<font><sz val="11"/><name val="Calibri"/></font>'
                '<font><b/><sz val="11"/><name val="Calibri"/></font>'
                "</fonts>"
                '<fills count="2">'
                '<fill><patternFill patternType="none"/></fill>'
                '<fill><patternFill patternType="gray125"/></fill>'
                "</fills>"
                '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
                '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
                '<cellXfs count="2">'
                '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
                '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
                "</cellXfs>"
                "</styleSheet>"
            ).encode("utf-8"),
        )
    return buf.getvalue()

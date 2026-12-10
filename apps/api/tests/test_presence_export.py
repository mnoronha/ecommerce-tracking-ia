"""Isolated unit tests for agency-only AI Presence CSV/XLSX export (Item 1)."""
from __future__ import annotations

import csv
import io
import zipfile
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.agency_api.v1.auth import SCOPE_INTERNAL_OPERATOR
from app.routers import presence
from app.services.noro_presence import export as presence_export


def _make_app(bypass_auth: bool = True) -> FastAPI:
    app = FastAPI()
    app.include_router(presence.router)
    if bypass_auth:
        app.dependency_overrides[SCOPE_INTERNAL_OPERATOR] = lambda: SimpleNamespace(
            role="agency_admin", client_id=None
        )
    return app


def test_extract_product_handle_parses_shopify_url():
    assert (
        presence_export.extract_product_handle(
            "https://lksneakers.com.br/products/air-jordan-1-low-smoke-grey-toe-1?currency=BRL&variant=123"
        )
        == "air-jordan-1-low-smoke-grey-toe-1"
    )
    assert presence_export.extract_product_handle("") == ""


def test_render_csv_utf8_bom_and_formula_neutralization():
    raw = presence_export.render_csv_bytes(
        ["titulo", "sku", "handle"],
        [["Tênis Air Jordan 1", "553560-052-38", "=CMD()"]],
    )
    assert raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(text)))
    assert rows[0] == ["titulo", "sku", "handle"]
    assert rows[1] == ["Tênis Air Jordan 1", "553560-052-38", "'=CMD()"]


def test_render_xlsx_produces_valid_3_sheet_ooxml_workbook():
    raw = presence_export.render_xlsx_bytes([
        ("Sem GTIN Online", ["titulo", "sku", "handle", "offer_id", "link"], [["Tênis X", "SKU1", "tenis-x", "SKU1", "https://ex.com/products/tenis-x"]]),
        ("Erros Merchant Online", ["titulo", "motivo"], [["Moletom Y", "Inappropriate image"]]),
        ("Schema Product Invalido", ["url", "motivo"], [["https://ex.com/products/p1", "Schema ausente"]]),
    ])
    with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
        names = set(zf.namelist())
        assert "[Content_Types].xml" in names
        assert "xl/workbook.xml" in names
        assert "xl/worksheets/sheet1.xml" in names
        assert "xl/worksheets/sheet2.xml" in names
        assert "xl/worksheets/sheet3.xml" in names
        wb_xml = zf.read("xl/workbook.xml").decode("utf-8")
        assert "Sem GTIN Online" in wb_xml
        assert "Erros Merchant Online" in wb_xml
        assert "Schema Product Invalido" in wb_xml
        s1_xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
        assert "Tênis X" in s1_xml


def test_build_presence_export_datasets_paginates_and_filters_online_only():
    # Simulate 2 pages (1,000 + 2 rows) on merchant_products to prove pagination > 1,000 works
    page1 = [
        {
            "product_id": f"online:pt:BR:SKU-{i}",
            "offer_id": f"SKU-{i}",
            "title": f"Produto {i}",
            "mpn": f"SKU-{i}",
            "link": f"https://lksneakers.com.br/products/prod-{i}?variant={i}",
            "gtin": "" if i < 1000 else "7891234567890",
            "channel": "online",
        }
        for i in range(1000)
    ]
    page2 = [
        {
            "product_id": "online:pt:BR:SKU-1000",
            "offer_id": "SKU-1000",
            "title": "Produto 1000",
            "mpn": "SKU-1000",
            "link": "https://lksneakers.com.br/products/prod-1000",
            "gtin": None,
            "channel": "online",
        },
        {
            "product_id": "online:pt:BR:SKU-OK",
            "offer_id": "SKU-OK",
            "title": "Produto Com GTIN",
            "mpn": "SKU-OK",
            "link": "https://lksneakers.com.br/products/prod-ok",
            "gtin": "7890000000001",
            "channel": "online",
        },
    ]

    sb = MagicMock()
    mp_call_count = {"n": 0}

    def _table(name):
        t = MagicMock()
        if name == "merchant_products":
            # 1st call: latest snapshot_date lookup
            t.select.return_value.eq.return_value.order.return_value.limit.return_value.execute.return_value = (
                SimpleNamespace(data=[{"snapshot_date": "2026-12-09"}])
            )

            def _range(start, end):
                m = MagicMock()
                if start == 0:
                    m.execute.return_value = SimpleNamespace(data=page1)
                else:
                    m.execute.return_value = SimpleNamespace(data=page2)
                return m

            t.select.return_value.eq.return_value.eq.return_value.ilike.return_value.order.return_value.range.side_effect = _range
            mp_call_count["n"] += 1
        elif name == "merchant_product_statuses":
            t.select.return_value.eq.return_value.eq.return_value.range.return_value.execute.return_value = (
                SimpleNamespace(
                    data=[
                        {"product_id": "online:pt:BR:SKU-0", "destination": "video_ads", "approval_status": "disapproved"},
                        {"product_id": "local:pt:BR:LOC-1", "destination": "local_inventory", "approval_status": "disapproved"},
                    ]
                )
            )
        elif name == "merchant_product_issues":
            t.select.return_value.eq.return_value.eq.return_value.range.return_value.execute.return_value = (
                SimpleNamespace(
                    data=[
                        {
                            "product_id": "online:pt:BR:SKU-0",
                            "code": "attribute_violating_content_quality_policy",
                            "severity": "error",
                            "description": "Inappropriate image",
                            "attribute_name": "image link",
                            "destination": "shopping",
                            "is_resolved": False,
                        },
                        {
                            "product_id": "local:pt:BR:LOC-1",
                            "code": "missing_store_code",
                            "severity": "error",
                            "description": "Missing store code",
                            "attribute_name": "store_code",
                            "destination": "local_inventory",
                            "is_resolved": False,
                        },
                    ]
                )
            )
        elif name == "presence_audits":
            t.select.return_value.eq.return_value.eq.return_value.order.return_value.limit.return_value.execute.return_value = (
                SimpleNamespace(data=[{"id": "audit-1", "finished_at": "2026-12-10T10:00:00Z"}])
            )
        elif name == "presence_checks":
            t.select.return_value.eq.return_value.eq.return_value.limit.return_value.execute.return_value = (
                SimpleNamespace(
                    data=[{
                        "status": "WARN",
                        "fetched_at": "2026-12-10T10:00:00Z",
                        "evidence_snapshot": {
                            "sampled_count": 3,
                            "valid_count": 1,
                            "invalid_urls": [
                                "https://lksneakers.com.br/products/kasina-x-nike-air-max-1-won-ang-grey",
                                "https://lksneakers.com.br/products/nike-sb-dunk-low-court-purple",
                            ]
                        },
                    }]
                )
            )
        return t

    sb.table.side_effect = _table
    bundle = presence_export.build_presence_export_datasets(sb, {"id": "lk-uuid"})

    assert bundle["counts"]["missing_gtin"] == 1001
    # Local item MUST be excluded from merchant_errors
    assert bundle["counts"]["merchant_errors"] == 1
    err_row = bundle["datasets"]["merchant_errors"]["rows"][0]
    assert err_row[3] == "SKU-0"
    assert "Inappropriate image" in err_row[7]
    # Schema invalid URLs + coherent sample metadata (2 invalid of 3 tested, 1 valid)
    assert bundle["counts"]["schema_invalid"] == 2
    assert bundle["schema_sample"] == {"sampled_count": 3, "valid_count": 1, "invalid_count": 2}
    assert bundle["datasets"]["schema_invalid"]["rows"][0][1] == "kasina-x-nike-air-max-1-won-ang-grey"
    assert bundle["datasets"]["schema_invalid"]["rows"][0][3] == "2 inválidas de 3 testadas (1 válida)"


def test_export_endpoint_requires_auth_and_serves_xlsx_and_csv():
    # 1. Without auth -> 401/403
    unauth_client = TestClient(_make_app(bypass_auth=False))
    r_unauth = unauth_client.get("/presence/lk-sneakers/export?format=xlsx&dataset=all")
    assert r_unauth.status_code in (401, 403)

    # 2. Authenticated agency call -> XLSX & CSV
    client = TestClient(_make_app(bypass_auth=True))
    fake_bundle = {
        "snapshot_date": "2026-12-09",
        "datasets": {
            "missing_gtin": {
                "sheet_name": "Sem GTIN Online",
                "headers": ["titulo", "sku", "handle", "offer_id", "link"],
                "rows": [["Tênis X", "SKU1", "tenis-x", "SKU1", "https://lksneakers.com.br/products/tenis-x"]],
            },
            "merchant_errors": {
                "sheet_name": "Erros Merchant Online",
                "headers": ["titulo", "sku", "handle", "offer_id", "status_aprovacao", "destinos_afetados", "codigos_erro", "motivo", "link"],
                "rows": [],
            },
            "schema_invalid": {
                "sheet_name": "Schema Product Invalido",
                "headers": ["url", "handle", "status", "motivo", "data_auditoria"],
                "rows": [["https://lksneakers.com.br/products/p1", "p1", "INVALID", "Ausente", "2026-12-10"]],
            },
        },
        "counts": {"missing_gtin": 1, "merchant_errors": 0, "schema_invalid": 1, "total": 2},
    }

    with (
        patch.object(presence, "get_supabase", return_value=MagicMock()),
        patch.object(presence, "_resolve_client", return_value={"id": "lk-uuid", "client_id": "lk-sneakers"}),
        patch.object(presence, "build_presence_export_datasets", return_value=fake_bundle),
    ):
        r_xlsx = client.get("/presence/lk-sneakers/export?format=xlsx&dataset=all")
        assert r_xlsx.status_code == 200
        assert "spreadsheetml" in r_xlsx.headers["content-type"]
        assert "attachment;" in r_xlsx.headers["content-disposition"]
        assert r_xlsx.headers["x-export-row-count"] == "2"

        r_csv = client.get("/presence/lk-sneakers/export?format=csv&dataset=missing_gtin")
        assert r_csv.status_code == 200
        assert "text/csv" in r_csv.headers["content-type"]
        assert "SKU1" in r_csv.content.decode("utf-8-sig")

        r_bad = client.get("/presence/lk-sneakers/export?format=csv&dataset=all")
        assert r_bad.status_code == 400

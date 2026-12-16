from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.routers import presence
from app.services.noro_presence import report_delivery


def test_approval_is_bound_to_exact_report_version(monkeypatch):
    payload = {"client": {"id": str(uuid4())}, "client_view": {"opening_highlights": ["Versão A"]}}
    version = report_delivery.report_version(payload)
    decision = {"new_data": {"version": version, "approved": True}}
    monkeypatch.setattr(report_delivery, "paginate_query", lambda *a, **kw: [decision])
    assert report_delivery.is_approved(Mock(), payload["client"]["id"], version)
    new_version = report_delivery.report_version({**payload, "client_view": {"opening_highlights": ["Versão B"]}})
    assert not report_delivery.is_approved(Mock(), payload["client"]["id"], new_version)
    decision["new_data"]["approved"] = False
    assert not report_delivery.is_approved(Mock(), payload["client"]["id"], version)


def test_stale_approval_is_rejected_before_write(monkeypatch):
    cid = uuid4()
    write = Mock()
    monkeypatch.setattr(presence, "get_supabase", Mock())
    monkeypatch.setattr(presence, "_resolve_client", lambda _: {"id": str(cid)})
    monkeypatch.setattr(presence, "_report_content", lambda *_: {"audit": {"id": "current"}})
    monkeypatch.setattr(presence, "record_decision", write)
    with pytest.raises(HTTPException) as exc:
        presence.set_presence_report_approval(
            cid, presence.PresenceReportApproval(version="0" * 64, approved=True),
            SimpleNamespace(subject=None),
        )
    assert exc.value.status_code == 409
    write.assert_not_called()

from app.services.noro_presence import checks, robots_access


def test_bot_denial_is_critical_when_control_succeeds(monkeypatch):
    def public_page(url, hosts, content_type="text/html", *, user_agent="NoroPresenceAudit"):
        if url.endswith("robots.txt"):
            return "User-agent: *\nDisallow:", url, 200
        if user_agent == "PerplexityBot":
            return "", url, 403
        return "<html>Public page</html>", url, 200

    monkeypatch.setattr(robots_access, "_safe_public_html", public_page)
    result = checks.check_access_robots("example.com")
    assert result.status == "FAIL"
    assert result.findings[0].severity == "CRITICAL"
    assert result.evidence_snapshot["search_blocked"] == ["PerplexityBot"]


def test_shared_http_denial_is_inconclusive(monkeypatch):
    monkeypatch.setattr(robots_access, "_safe_public_html", lambda url, *a, **kw: ("", url, 403))
    result = checks.check_access_robots("example.com")
    assert result.status == "UNKNOWN"
    assert not result.findings


def test_verified_search_bot_user_agent_denial_is_inconclusive(monkeypatch):
    def public_page(url, hosts, content_type="text/html", *, user_agent="NoroPresenceAudit"):
        if url.endswith("robots.txt"):
            return "User-agent: *\nDisallow:", url, 200
        if user_agent in {"Googlebot", "Bingbot"}:
            return "", url, 403
        return "<html>Public page</html>", url, 200

    monkeypatch.setattr(robots_access, "_safe_public_html", public_page)
    result = checks.check_access_robots("example.com")
    assert result.status == "UNKNOWN"
    assert result.evidence_snapshot["search_inconclusive"] == ["Googlebot", "Bingbot"]
    assert not result.findings

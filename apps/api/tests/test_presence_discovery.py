from app.services.noro_presence import bing_webmaster, checks, discovery
from app.services.noro_presence.models import CheckResult
from app.services.noro_presence.scoring import compute_scores


def test_bing_search_requires_an_organic_result_on_the_exact_domain(monkeypatch):
    monkeypatch.delenv("BING_WEBMASTER_API_KEY", raising=False)
    monkeypatch.setattr(discovery, "_safe_public_html", lambda *args: (
        '<a href="https://example.com/">menu</a>'
        '<li class="b_algo"><h2><a href="https://example.com.other.test/">other</a></h2></li>',
        "https://www.bing.com/search",
        200,
    ))
    assert checks.check_bing_indexing("example.com").status == "UNKNOWN"

    monkeypatch.setattr(discovery, "_safe_public_html", lambda *args: (
        '<li class="b_algo"><h2><a href="https://www.example.com/info">result</a></h2></li>',
        "https://www.bing.com/search",
        200,
    ))
    assert checks.check_bing_indexing("example.com").status == "PASS"


def test_citable_check_respects_robots_and_only_keeps_structural_evidence(monkeypatch):
    fetched = []

    def fetch(url, hosts, content_type="text/html"):
        fetched.append(url)
        if url.endswith("robots.txt"):
            return "User-agent: *\nDisallow: /pages/private", url, 200
        return (
            '<script>private</script><a href="/pages/private">private</a>'
            '<h2>Qual é o horário?</h2><p>A unidade fica aberta de segunda a sexta.</p>',
            url, 200,
        )

    monkeypatch.setattr(discovery, "_safe_public_html", fetch)
    result = checks.check_citable_content("example.com")
    assert result.status == "PASS"
    assert result.evidence_snapshot["direct_answer_candidates"] == 1
    assert "Qual é" not in str(result.evidence_snapshot)
    assert fetched == ["https://example.com/robots.txt", "https://example.com/"]


def test_public_fetch_rejects_private_dns_before_making_a_connection(monkeypatch):
    monkeypatch.setattr(discovery.socket, "getaddrinfo", lambda *args, **kwargs: [(0, 0, 0, "", ("127.0.0.1", 443))])
    assert discovery._safe_public_html("https://example.com/", {"example.com"})[2] == 0


def test_inconclusive_bing_changes_coverage_without_changing_score():
    valid = CheckResult("access.robots", "seo", "PASS", 3, "HIGH")
    bing = checks.check_bing_indexing(None)
    before = compute_scores([valid])
    after = compute_scores([valid, bing])
    assert bing.status == "UNKNOWN"
    assert before["score_total"] == after["score_total"] == 100
    assert after["audit_coverage"] == 0.6
    assert after["area_coverages"]["seo"] == 0.6


def test_webmaster_loads_latest_index_count_and_keeps_only_aggregate_issues(monkeypatch):
    monkeypatch.setenv("BING_WEBMASTER_API_KEY", "fixture")
    fixtures = {
        "GetCrawlStats": [
            {"Date": "2026-12-14", "InIndex": 12},
            {"Date": "2026-12-12", "InIndex": 9},
        ],
        "GetUrlInfo": {"Url": "https://example.com/", "HttpStatus": 200},
        "GetCrawlIssues": [{"Url": "https://example.com/private-path", "Issues": 32}],
    }

    def fake_read(method, params):
        assert params["siteUrl"] == "https://example.com/"
        assert params["apikey"] == "fixture"
        return 200, fixtures[method]

    monkeypatch.setattr(bing_webmaster, "_read", fake_read)
    monkeypatch.setattr(discovery, "_safe_public_html", lambda *args: ("", "", 503))
    result = checks.check_bing_indexing("example.com")
    assert result.status == "PASS"
    assert result.evidence_snapshot["public_match"] is None
    assert result.evidence_snapshot["webmaster_indexed_pages"] == 12
    assert result.evidence_snapshot["webmaster_indexed_pages_as_of"] == "2026-12-14"
    assert result.evidence_snapshot["webmaster_crawl_issues"] == {"urls_reported": 1, "by_issue_mask": {"32": 1}}
    assert "fixture" not in str(result.evidence_snapshot)
    assert "private-path" not in str(result.evidence_snapshot)


def test_webmaster_is_disabled_without_key_and_denied_access_is_inconclusive(monkeypatch):
    monkeypatch.delenv("BING_WEBMASTER_API_KEY", raising=False)
    monkeypatch.setattr(bing_webmaster, "_read", lambda *args: (_ for _ in ()).throw(AssertionError()))
    assert bing_webmaster.collect_bing_webmaster("https://example.com/") == {"webmaster": "unconfigured"}

    monkeypatch.setenv("BING_WEBMASTER_API_KEY", "fixture")
    calls = []

    def deny(method, params):
        calls.append(method)
        return 403, None

    monkeypatch.setattr(bing_webmaster, "_read", deny)
    monkeypatch.setattr(discovery, "_safe_public_html", lambda *args: ("", "", 503))
    result = checks.check_bing_indexing("example.com")
    assert result.status == "UNKNOWN"
    assert calls == ["GetCrawlStats"]

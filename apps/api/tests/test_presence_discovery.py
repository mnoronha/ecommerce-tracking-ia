from app.services.noro_presence import checks, discovery


def test_bing_search_requires_an_organic_result_on_the_exact_domain(monkeypatch):
    monkeypatch.delenv("BING_WEBMASTER_ACCESS_TOKEN", raising=False)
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

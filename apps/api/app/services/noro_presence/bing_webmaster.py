"""Read Bing Webmaster evidence without logging requests containing the API key."""

from collections import Counter
from datetime import datetime, timezone
import http.client
import json
import os
import re
from urllib.parse import urlencode

_HOST = "ssl.bing.com"
_BASE = "/webmaster/api.svc/json/"
_MAX_BYTES = 4_000_000


def _read(method: str, params: dict[str, str]) -> tuple[int | None, object]:
    # The API requires its key in the query string. Use an uninstrumented
    # connection and never expose the request URL, error body, or exceptions.
    connection = http.client.HTTPSConnection(_HOST, timeout=6)
    try:
        connection.request("GET", f"{_BASE}{method}?{urlencode(params)}", headers={
            "Accept": "application/json", "Accept-Encoding": "identity",
        })
        response = connection.getresponse()
        if response.status != 200:
            return response.status, None
        body = response.read(_MAX_BYTES + 1)
        if len(body) <= _MAX_BYTES:
            envelope = json.loads(body)
            if isinstance(envelope, dict):
                return response.status, envelope.get("d")
    except (OSError, http.client.HTTPException, ValueError, UnicodeError):
        pass
    finally:
        connection.close()
    return None, None


def _date(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        dotnet = re.fullmatch(r"/Date\((-?\d+)(?:[+-]\d{4})?\)/", value)
        if dotnet:
            return datetime.fromtimestamp(int(dotnet[1]) / 1000, tz=timezone.utc)
        parsed = datetime.fromisoformat(value)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except (ValueError, OSError, OverflowError):
        return None


def collect_bing_webmaster(site_url: str) -> dict:
    """Return bounded, aggregate evidence for the configured HTTPS property."""
    key = os.getenv("BING_WEBMASTER_API_KEY", "").strip()
    if not key:
        return {"webmaster": "unconfigured"}

    common = {"apikey": key, "siteUrl": site_url}
    stats_status, stats = _read("GetCrawlStats", common)
    evidence: dict = {
        "webmaster": "unavailable",
        "webmaster_http_statuses": {"crawl_stats": stats_status},
    }
    if stats_status in {401, 403}:
        return evidence

    url_status, info = _read("GetUrlInfo", {**common, "url": json.dumps(site_url)})
    issues_status, issues = _read("GetCrawlIssues", common)
    evidence["webmaster_http_statuses"].update(url_info=url_status, crawl_issues=issues_status)

    if isinstance(info, dict) and info.get("Url"):
        crawled = _date(info.get("LastCrawledDate"))
        http_status = info.get("HttpStatus")
        evidence["webmaster_url_info"] = {
            "http_status": http_status if type(http_status) is int and 100 <= http_status <= 599 else None,
            "last_crawled": crawled.date().isoformat() if crawled and crawled.year > 1970 else None,
        }
    if isinstance(issues, list) and all(isinstance(row, dict) for row in issues):
        counts = Counter(str(row["Issues"]) for row in issues if type(row.get("Issues")) is int)
        evidence["webmaster_crawl_issues"] = {"urls_reported": len(issues), "by_issue_mask": dict(counts)}
    if isinstance(stats, list):
        indexed = []
        for row in stats:
            if not isinstance(row, dict) or type(row.get("InIndex")) is not int or row["InIndex"] < 0:
                continue
            measured_at = _date(row.get("Date"))
            if measured_at:
                indexed.append((measured_at, row["InIndex"]))
        if indexed:
            measured_at, count = max(indexed, key=lambda item: item[0])
            evidence["webmaster_indexed_pages"] = count
            evidence["webmaster_indexed_pages_as_of"] = measured_at.date().isoformat()

    if any(field in evidence for field in ("webmaster_url_info", "webmaster_crawl_issues", "webmaster_indexed_pages")):
        evidence["webmaster"] = "available"
    return evidence

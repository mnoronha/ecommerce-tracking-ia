"""Compare public HTTP responses for search-crawler user agents."""

from concurrent.futures import ThreadPoolExecutor

from ..robots_validator import _AI_BOTS, _is_bot_blocked, _parse_robots_rules
from .discovery import _safe_public_html


SEARCH_AGENTS = ("OAI-SearchBot", "Claude-SearchBot", "PerplexityBot", "Googlebot", "Bingbot")
_CONTROL = "NoroPresenceAudit"
_DENIAL = {401, 403, 451}
_CHALLENGE_MARKERS = ("cf-chl-", "/cdn-cgi/challenge-platform/", "captcha-delivery.com/captcha/")
_VERIFIED_SEARCH_AGENTS = {"Googlebot", "Bingbot"}


def probe_public_robots(domain: str) -> dict:
    base = domain.strip().lower().removeprefix("www.")
    hosts = {base, "www." + base}
    url = f"https://{domain}/"
    text, _, robots_status = _safe_public_html(url + "robots.txt", hosts, "")
    rules = _parse_robots_rules(text) if robots_status == 200 else {}
    agents = tuple(dict.fromkeys((*SEARCH_AGENTS, *(bot["user_agent"] for bot in _AI_BOTS))))

    def fetch(agent: str) -> tuple[str, dict]:
        body, _, status = _safe_public_html(url, hosts, user_agent=agent)
        challenge = any(marker in body.lower() for marker in _CHALLENGE_MARKERS)
        # A user-agent probe does not originate from the verified crawler's network.
        verification_limited = agent in _VERIFIED_SEARCH_AGENTS and status == 403
        return agent, {
            "status": status or None,
            "challenge": challenge,
            "html": status == 200 and bool(body) and not challenge,
            "verification_limited": verification_limited,
        }

    with ThreadPoolExecutor(max_workers=3) as pool:
        responses = dict(pool.map(fetch, (_CONTROL, *SEARCH_AGENTS)))
    control = responses.pop(_CONTROL)
    robots_blocked = [agent for agent in agents if _is_bot_blocked(rules, agent)]
    http_blocked = [
        agent for agent, result in responses.items()
        if control["html"]
        and not result["verification_limited"]
        and (result["status"] in _DENIAL or result["challenge"])
    ]
    return {
        "domain": domain, "url": url, "robots_status": robots_status or None,
        "bots_checked": len(agents), "blocked_bots": robots_blocked,
        "http_control": control, "http_by_agent": responses, "http_blocked": http_blocked,
        "search_blocked": [agent for agent in SEARCH_AGENTS if agent in robots_blocked or agent in http_blocked],
        "search_inconclusive": [
            agent for agent, result in responses.items()
            if not result["html"] and agent not in robots_blocked and agent not in http_blocked
        ],
    }

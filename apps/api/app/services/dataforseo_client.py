"""
DataForSEO API client — sync, used for AI Visibility automatic collection.

Supports both:
- Camada 1 (Presença nas respostas — PRD v2):
    * Standard queue:
        - chatgpt:  /v3/ai_optimization/chat_gpt/llm_scraper/task_post + /task_get/advanced/{id}
        - gemini:   /v3/ai_optimization/gemini/llm_scraper/task_post   + /task_get/advanced/{id}
        - ai_mode:  /v3/serp/google/ai_mode/task_post                  + /task_get/advanced/{id}
    * Live endpoints:
        - perplexity: /v3/ai_optimization/perplexity/llm_responses/live
        - claude:     /v3/ai_optimization/claude/llm_responses/live
- Camada 2 (Demanda real):
    * POST /v3/ai_optimization/llm_mentions/live/advanced
- Balance:
    * GET  /v3/appendix/user_data
"""

import base64
import logging
from decimal import Decimal
from typing import Optional

import httpx

from ..config import settings

logger = logging.getLogger(__name__)

_BASE_URL = "https://api.dataforseo.com"

# Pricing estimates (USD per unit)
COST_PER_LLM_MENTION = 0.001
LAYER1_ESTIMATED_UNIT_COST = {
    "chatgpt": 0.0012,
    "gemini": 0.0012,
    "ai_mode": 0.0012,
    "perplexity": 0.0065,
    "claude": 0.0185,
}

LAYER1_STANDARD_ENDPOINTS = {
    "chatgpt": "/v3/ai_optimization/chat_gpt/llm_scraper",
    "gemini": "/v3/ai_optimization/gemini/llm_scraper",
    "ai_mode": "/v3/serp/google/ai_mode",
}

LAYER1_LIVE_ENDPOINTS = {
    "perplexity": "/v3/ai_optimization/perplexity/llm_responses/live",
    "claude": "/v3/ai_optimization/claude/llm_responses/live",
}

LAYER1_DEFAULT_MODELS = {
    "perplexity": "sonar",
    "claude": "claude-haiku-4-5",
}

PENDING_STATUS_CODES = frozenset({20100, 40601, 40602})


class DataForSEOError(Exception):
    def __init__(self, msg: str, status_code: Optional[int] = None):
        super().__init__(msg)
        self.api_status_code = status_code


class DataForSEOClient:
    def __init__(self):
        self._login = settings.DATAFORSEO_LOGIN
        self._password = settings.DATAFORSEO_PASSWORD
        if not self._login or not self._password:
            raise DataForSEOError("DATAFORSEO_LOGIN / DATAFORSEO_PASSWORD not configured in env")

    def _auth_header(self) -> dict:
        token = base64.b64encode(f"{self._login}:{self._password}".encode()).decode()
        return {
            "Authorization": f"Basic {token}",
            "Content-Type": "application/json",
        }

    def _post(self, path: str, payload: list, *, timeout: float = 90.0) -> dict:
        url = f"{_BASE_URL}{path}"
        try:
            resp = httpx.post(url, json=payload, headers=self._auth_header(), timeout=timeout)
        except httpx.TimeoutException:
            raise DataForSEOError(f"Timeout calling DataForSEO {path}")
        except httpx.RequestError as exc:
            raise DataForSEOError(f"Network error calling {path}: {exc}")

        if resp.status_code != 200:
            raise DataForSEOError(
                f"HTTP {resp.status_code} from DataForSEO {path}: {resp.text[:300]}",
                status_code=resp.status_code,
            )

        data = resp.json()
        api_status = data.get("status_code")
        # 20000 = OK, 20100 = task_created (async), both are success
        if api_status not in (20000, 20100):
            msg = data.get("status_message") or f"API error {api_status}"
            raise DataForSEOError(msg, status_code=api_status)

        return data

    def _get(self, path: str, *, timeout: float = 30.0) -> dict:
        url = f"{_BASE_URL}{path}"
        try:
            resp = httpx.get(url, headers=self._auth_header(), timeout=timeout)
        except httpx.TimeoutException:
            raise DataForSEOError(f"Timeout calling DataForSEO GET {path}")
        except httpx.RequestError as exc:
            raise DataForSEOError(f"Network error calling GET {path}: {exc}")

        if resp.status_code != 200:
            raise DataForSEOError(
                f"HTTP {resp.status_code} from DataForSEO GET {path}: {resp.text[:300]}",
                status_code=resp.status_code,
            )
        return resp.json()

    # ── Camada 1: Standard batch + Live endpoints ─────────────────────────────

    def post_layer1_standard_batch(
        self,
        mode: str,
        keywords: list[str],
        *,
        location_code: int = 2076,
        language_code: str = "pt",
        priority: int = 1,
        keyword_locations: Optional[dict[str, int]] = None,
    ) -> dict:
        """
        Submit a batch of prompts to a Layer 1 Standard endpoint
        (`chatgpt`, `gemini`, or `ai_mode`).
        Falls back to country-level Brazil (2076) if a city-level location_code
        is rejected with status_code 40501 on LLM scraper endpoints.
        """
        if mode not in LAYER1_STANDARD_ENDPOINTS:
            raise ValueError(f"Unsupported Layer 1 standard mode: {mode}")
        if not keywords:
            return {"tasks": [], "cost": 0.0, "status_code": 20000}

        lang = "pt-BR" if mode in {"gemini", "ai_mode"} and language_code.startswith("pt") else language_code
        path = f"{LAYER1_STANDARD_ENDPOINTS[mode]}/task_post"

        def _build_tasks(loc: int) -> list[dict]:
            return [
                {
                    "keyword": kw,
                    "location_code": (keyword_locations or {}).get(kw, loc),
                    "language_code": lang,
                    "priority": priority,
                }
                for kw in keywords[:100]
            ]

        envelope = self._post(path, _build_tasks(location_code), timeout=120.0)
        tasks = envelope.get("tasks") or []
        if (
            location_code != 2076
            and not keyword_locations
            and tasks
            and Decimal(str(envelope.get("cost") or "0")) == 0
            and all(t.get("status_code") == 40501 for t in tasks)
            and any("location_code" in (t.get("status_message") or "").lower() for t in tasks)
        ):
            logger.info(
                "dataforseo: mode=%s rejected city location_code=%s, retrying with 2076 (BR)",
                mode,
                location_code,
            )
            envelope = self._post(path, _build_tasks(2076), timeout=120.0)
        return envelope

    def get_layer1_standard_result(self, mode: str, task_id: str) -> dict:
        """Retrieve a completed Layer 1 Standard task by `task_id`."""
        if mode not in LAYER1_STANDARD_ENDPOINTS:
            raise ValueError(f"Unsupported Layer 1 standard mode: {mode}")
        path = f"{LAYER1_STANDARD_ENDPOINTS[mode]}/task_get/advanced/{task_id}"
        return self._get(path, timeout=30.0)

    def query_layer1_live(
        self,
        mode: str,
        prompt_text: str,
        *,
        model_name: Optional[str] = None,
        country_iso_code: str = "BR",
        max_output_tokens: int = 512,
    ) -> dict:
        """Execute a single Layer 1 Live LLM response call (`perplexity` or `claude`)."""
        if mode not in LAYER1_LIVE_ENDPOINTS:
            raise ValueError(f"Unsupported Layer 1 live mode: {mode}")
        request: dict = {
            "user_prompt": prompt_text,
            "model_name": model_name or LAYER1_DEFAULT_MODELS[mode],
            "max_output_tokens": max_output_tokens,
            "web_search_country_iso_code": country_iso_code,
        }
        if mode == "claude":
            request["web_search"] = True
        return self._post(LAYER1_LIVE_ENDPOINTS[mode], [request], timeout=135.0)

    # ── Camada 2: LLM Mentions ────────────────────────────────────────────────

    def get_llm_mentions(
        self,
        keywords: list[str],
        target_domain: str,
        location_code: int = 2076,
        language_code: str = "pt",
        llms: Optional[list[str]] = None,
    ) -> dict:
        """Query LLM Mentions API (Layer 2) for each keyword across LLM platforms."""
        if not keywords:
            return {"tasks": [], "status_code": 20000}

        llms = llms or ["chatgpt", "gemini", "perplexity"]
        clean_domain = (
            target_domain
            .removeprefix("https://")
            .removeprefix("http://")
            .rstrip("/")
        )

        tasks = [
            {
                "keyword": kw,
                "target_type": "domain",
                "target_domain": clean_domain,
                "location_code": location_code,
                "language_code": language_code,
                "platforms": llms,
            }
            for kw in keywords[:100]
        ]

        return self._post("/v3/ai_optimization/llm_mentions/live/advanced", tasks)

    # ── Account balance ───────────────────────────────────────────────────────

    def get_user_balance(self) -> Decimal:
        """Read current DataForSEO account balance in USD via `/v3/appendix/user_data`."""
        envelope = self._get("/v3/appendix/user_data", timeout=20.0)
        task = (envelope.get("tasks") or [{}])[0]
        if envelope.get("status_code") != 20000 or task.get("status_code") != 20000:
            raise DataForSEOError("DataForSEO user_data balance unavailable")
        result = (task.get("result") or [{}])[0]
        balance = Decimal(str((result.get("money") or {}).get("balance", "0")))
        if not balance.is_finite():
            raise DataForSEOError("Invalid DataForSEO balance")
        return balance

    def get_account_balance(self) -> dict:
        """Returns {"balance": float, "bonus": float} in DataForSEO credits."""
        try:
            bal = float(self.get_user_balance())
            return {"balance": bal, "bonus": 0.0}
        except Exception:
            data = self._post("/v2/account_data/balance/live", [{}])
            tasks = data.get("tasks") or [{}]
            result = ((tasks[0] or {}).get("result") or [{}])[0] or {}
            return {
                "balance": result.get("balance", 0),
                "bonus": result.get("bonus_balance", 0),
            }

    # ── Static helpers ────────────────────────────────────────────────────────

    @staticmethod
    def estimate_cost(num_keywords: int, num_llms: int) -> float:
        """Estimate USD cost for one Layer 2 collection run (no network call)."""
        return num_keywords * num_llms * COST_PER_LLM_MENTION

    @staticmethod
    def estimate_layer1_cost(num_keywords: int, modes: list[str]) -> float:
        """Estimate USD cost for a Layer 1 run over the requested modes."""
        per_kw = sum(LAYER1_ESTIMATED_UNIT_COST.get(m, 0.005) for m in modes)
        return round(num_keywords * per_kw, 6)

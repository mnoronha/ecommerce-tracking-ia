"""Collect one paid DataForSEO sample for LK Sneakers and save aggregate evidence."""
import argparse
import json
import logging
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "apps" / "api"))

from app.services.dataforseo_client import DataForSEOClient, DataForSEOError
from app.services.prompt_templates import get_templates

MODES = {
    "chatgpt": "/v3/ai_optimization/chat_gpt/llm_scraper/live/advanced",
    "gemini": "/v3/ai_optimization/gemini/llm_scraper/live/advanced",
    "ai_mode": "/v3/serp/google/ai_mode/live/advanced",
    "claude": "/v3/ai_optimization/claude/llm_responses/live",
    "perplexity": "/v3/ai_optimization/perplexity/llm_responses/live",
}
BRAND = re.compile(r"\bLK\s+Sneakers\b", re.IGNORECASE)
RESPONSE_FIELDS = ("items", "markdown", "search_results", "citations")


def response_evidence(result):
    return [item[key] for item in result for key in RESPONSE_FIELDS if item.get(key)]


def collect(client, mode, question, template_id, models, domain):
    if mode in models:
        request = {"user_prompt": question, "model_name": models[mode], "max_output_tokens": 512, "web_search_country_iso_code": "BR"}
        if mode == "claude":
            request["web_search"] = True
    else:
        request = {"keyword": question, "location_code": 2076, "language_code": "pt"}
    row = {
        "mode": mode, "template_id": template_id, "cost_usd": None,
        "appearance": None, "model": request.get("model_name"),
        "location": "BR", "language": "pt-BR",
    }
    try:
        envelope = client._post(MODES[mode], [request], timeout=135)
        task = (envelope.get("tasks") or [{}])[0]
        result = task.get("result") or []
        row.update(task_id=task.get("id"), status_code=task.get("status_code"),
                   cost_usd=envelope.get("cost") if envelope.get("cost") is not None else task.get("cost"))
        evidence = response_evidence(result)
        if task.get("status_code") == 20000 and evidence:
            matchable = json.dumps(evidence, ensure_ascii=False)
            cite = bool(re.search(r"(?<![\w.-])(?:www\.)?" + re.escape(domain) + r"(?![\w.-])", matchable, re.I))
            row.update(appearance=bool(BRAND.search(matchable)) or cite, domain_cited=cite,
                       model=result[0].get("model_name") or result[0].get("model") or row["model"])
    except DataForSEOError as exc:
        row.update(status_code=exc.api_status_code, error="DataForSEOError")
    except Exception as exc:
        row.update(error=type(exc).__name__)
    return row


def summarize(rows):
    summary = {}
    for mode in MODES:
        calls = [row for row in rows if row["mode"] == mode]
        billed = [Decimal(str(row["cost_usd"])) for row in calls if row["cost_usd"] is not None]
        success = [row for row in calls if isinstance(row["appearance"], bool) and row["cost_usd"] is not None]
        summary[mode] = {
            "calls": len(calls), "calls_with_cost": len(billed),
            "known_cost_usd": str(sum(billed)) if billed else None,
            "monthly_projection_usd": str(sum(Decimal(str(row["cost_usd"])) for row in success) * 250 / len(success)) if success else None,
        }
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--claude-model", default="claude-haiku-4-5")
    parser.add_argument("--perplexity-model", default="sonar")
    parser.add_argument("--lk-domain", required=True, help="Domínio público da LK Sneakers, sem protocolo.")
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    try:
        client = DataForSEOClient()
    except DataForSEOError:
        parser.exit(2, "Credenciais do DataForSEO indisponíveis. Nenhuma chamada executada.\n")
    # Select stable, distinct sneaker templates. Do not substitute fabricated prompts.
    try:
        templates = sorted(get_templates(vertical="sneakers"), key=lambda row: str(row["id"]))
    except Exception:
        parser.exit(2, "Não foi possível ler os templates ativos de sneakers.\n")
    selected = {}
    for row in templates:
        question = row["prompt_text"].strip()
        if question and len(question) <= 500:
            selected.setdefault(question, row["id"])
    if len(selected) < 10:
        parser.exit(2, f"Há apenas {len(selected)} templates de sneakers elegíveis. Nenhuma chamada executada.\n")

    questions = list(selected.items())[:10]
    models = {"claude": args.claude_model, "perplexity": args.perplexity_model}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    calls = []
    with args.output.open("x", encoding="utf-8") as file, ThreadPoolExecutor(max_workers=5) as pool:
        for question, tid in questions:
            batch = [pool.submit(collect, client, mode, question, tid, models, args.lk_domain) for mode in MODES]
            calls.extend(future.result() for future in batch)
            file.seek(0)
            json.dump({"pilot": "lk-sneakers", "recorded_at": datetime.now(timezone.utc).isoformat(),
                       "calls": calls, "costs_by_mode": summarize(calls)}, file, indent=2, ensure_ascii=False)
            file.truncate()
            file.flush()


if __name__ == "__main__":
    main()

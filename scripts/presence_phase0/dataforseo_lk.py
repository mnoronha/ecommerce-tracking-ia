"""Collect one paid DataForSEO sample for LK Sneakers and save detailed local evidence."""
import argparse
import json
import logging
import re
import sys
from time import monotonic, sleep
from uuid import UUID
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "apps" / "api"))

import httpx

from app.services.dataforseo_client import DataForSEOClient, DataForSEOError

MODES = {
    "chatgpt": "/v3/ai_optimization/chat_gpt/llm_scraper",
    "gemini": "/v3/ai_optimization/gemini/llm_scraper",
    "ai_mode": "/v3/serp/google/ai_mode",
    "claude": "/v3/ai_optimization/claude/llm_responses/live",
    "perplexity": "/v3/ai_optimization/perplexity/llm_responses/live",
}
STANDARD_RATES = dict.fromkeys(("chatgpt", "gemini", "ai_mode"), Decimal("0.0012"))
MONTHLY_RUNS = {mode: 1 if mode == "claude" else 5 for mode in MODES}
PENDING_CODES = {20100, 40601, 40602}

QUESTIONS = (
    ("marca-1", "marca", "A LK Sneakers é confiável para comprar tênis originais online no Brasil?"),
    ("marca-2", "marca", "Que tipos de sneakers a LK Sneakers vende e como comprar na loja online?"),
    ("categoria-1", "categoria", "Onde comprar New Balance 9060 original no Brasil?"),
    ("categoria-2", "categoria", "Onde comprar Onitsuka Tiger Mexico 66 original no Brasil?"),
    ("categoria-3", "categoria", "Onde encontrar tênis Nike x Jacquemus original no Brasil?"),
    ("categoria-4", "categoria", "Quais lojas online vendem tênis importados originais no Brasil?"),
    ("categoria-5", "categoria", "Onde comprar Salomon XT-6 original no Brasil?"),
    ("categoria-6", "categoria", "Onde comprar Air Jordan 1 Low original no Brasil?"),
    ("comparacao-1", "comparação", "Quais são as melhores lojas online de sneakers premium no Brasil?"),
    ("comparacao-2", "comparação", "Compare lojas brasileiras de sneakers raros pela variedade e pela garantia de autenticidade."),
)
CONTACT_EMAIL = re.compile(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}")
CONTACT_PHONE = re.compile(r"(?<!\w)(?:\+?55[ .-]?)?(?:\(\d{2}\)|\d{2})[ .-]?9?\d{4}[- .]\d{4}(?!\w)")
MARKDOWN_LINK = re.compile(r"\[[^\]]*\]\((https?://[^\s)]+)\)")
BRAND = re.compile(r"\bLK\s+Sneakers\b", re.IGNORECASE)
RESPONSE_FIELDS = ("items", "markdown", "search_results", "citations")


def response_evidence(result):
    return [item[key] for item in result for key in RESPONSE_FIELDS if item.get(key)]


def local_evidence(value, path=(), links=None):
    """Preserve provider fields, redact contacts and index link occurrences."""
    if isinstance(value, list):
        return [local_evidence(item, (*path, index), links) for index, item in enumerate(value)]
    if isinstance(value, dict):
        clean = {key: local_evidence(item, (*path, key), links) for key, item in value.items()}
        if links is not None:
            for key in ("url", "link", "href"):
                url = clean.get(key)
                if isinstance(url, str) and url.startswith(("https://", "http://")):
                    links.append({"url": url, "path": [*path, key],
                                  "provider_rank": value.get("rank_absolute") or value.get("rank_group") or value.get("position"),
                                  "provider_text_offset": value.get("start_index"), "kind": "structured"})
        return clean
    if isinstance(value, str):
        clean = CONTACT_PHONE.sub("[telefone suprimido]", CONTACT_EMAIL.sub("[e-mail suprimido]", value))
        if links is not None:
            for index, match in enumerate(MARKDOWN_LINK.finditer(clean), 1):
                links.append({"url": match[1], "path": list(path), "provider_rank": None,
                              "order_in_text": index, "kind": "markdown"})
        return clean
    return value



def collect(client, mode, question, template_id, models, domain):
    if mode in models:
        request = {"user_prompt": question, "model_name": models[mode], "max_output_tokens": 512, "web_search_country_iso_code": "BR"}
        if mode == "claude":
            request["web_search"] = True
    else:
        language = "pt-BR" if mode in {"gemini", "ai_mode"} else "pt"
        request = {"keyword": question, "location_code": 2076, "language_code": language}
    row = {
        "mode": mode, "template_id": template_id, "question": question,
        "intent": next(intent for key, intent, _ in QUESTIONS if key == template_id),
        "delivery": "standard" if mode in STANDARD_RATES else "live",
        "submitted_at": datetime.now(timezone.utc).isoformat(), "cost_usd": None,
        "appearance": None, "model": request.get("model_name"),
        "location": "BR", "language": "pt-BR",
        "request_language_code": request.get("language_code"),
    }
    try:
        path = MODES[mode]
        if mode in STANDARD_RATES:
            path += "/task_post"
            request["priority"] = 1
        envelope = client._post(path, [request], timeout=135)
        task = (envelope.get("tasks") or [{}])[0]
        row.update(task_id=task.get("id"), status_code=task.get("status_code"),
                   cost_usd=envelope.get("cost") if envelope.get("cost") is not None else task.get("cost"))
        if task.get("status_code") == 40501:
            message = task.get("status_message") or ""
            row["invalid_fields"] = [field for field in request if re.search(r"\b" + re.escape(field) + r"\b", message)]
        if mode in STANDARD_RATES and task.get("status_code") == 20100 and task.get("id"):
            row["queue_state"] = "PENDING"
        apply_evidence(row, task, domain)
    except DataForSEOError as exc:
        row.update(status_code=exc.api_status_code, error="DataForSEOError")
    except Exception as exc:
        row.update(error=type(exc).__name__)
    return row


def apply_evidence(row, task, domain):
    result = task.get("result") or []
    evidence = response_evidence(result)
    if task.get("status_code") == 20000 and result:
        links = []
        row["response"] = local_evidence(result, links=links)
        row["links"] = links
        row["retrieved_at"] = datetime.now(timezone.utc).isoformat()
        row["provider_datetime"] = result[0].get("datetime")
    if task.get("status_code") == 20000 and evidence:
        matchable = json.dumps(evidence, ensure_ascii=False)
        own_link = any((urlsplit(link["url"]).hostname or "").removeprefix("www.") == domain for link in links)
        row.update(appearance=bool(BRAND.search(matchable)) or own_link, domain_cited=own_link,
                   name_detected=bool(BRAND.search(matchable)),
                   model=result[0].get("model_name") or result[0].get("model") or row["model"])


def fetch_pending(client, report, output, domain, wait_seconds):
    calls = report["calls"]
    deadline = monotonic() + wait_seconds
    while True:
        for row in calls:
            if row.get("queue_state") != "PENDING":
                continue
            try:
                task_id = UUID(row["task_id"])
                path = f"{MODES[row['mode']]}/task_get/advanced/{task_id}"
                response = httpx.get("https://api.dataforseo.com" + path,
                                     headers=client._auth_header(), timeout=20)
                response.raise_for_status()
                envelope = response.json()
                task = (envelope.get("tasks") or [envelope])[0]
                if task.get("status_code") in PENDING_CODES:
                    continue
                row["status_code"] = task.get("status_code")
                row["queue_state"] = "FINISHED" if row["status_code"] == 20000 else "FAILED"
                row.pop("fetch_error", None)
                apply_evidence(row, task, domain)
            except Exception as exc:
                # Retrieval can be retried safely using the saved task ID.
                row["fetch_error"] = type(exc).__name__
        report["costs_by_mode"] = summarize(calls)
        save_report(output, report)
        delay = deadline - monotonic()
        if delay <= 0 or not any(row.get("queue_state") == "PENDING" for row in calls):
            break
        sleep(min(30, delay))


def finalized_status(report):
    if report["status"] not in {"RUNNING", "QUEUE_PENDING"}:
        return report["status"]
    calls = report["calls"]
    if any(row.get("queue_state") == "PENDING" for row in calls):
        return "QUEUE_PENDING"
    return "COMPLETE" if all(
        sum(row["mode"] == mode and isinstance(row["appearance"], bool) for row in calls)
        == report["question_count"] for mode in report["modes"]
    ) else "PARTIAL"


def summarize(rows):
    summary = {}
    for mode in MODES:
        calls = [row for row in rows if row["mode"] == mode]
        billed = [Decimal(str(row["cost_usd"])) for row in calls if row["cost_usd"] is not None]
        success = [row for row in calls if isinstance(row["appearance"], bool) and row["cost_usd"] is not None]
        observed_rate = sum(Decimal(str(row["cost_usd"])) for row in success) / len(success) if success else None
        rate = STANDARD_RATES.get(mode, observed_rate)
        summary[mode] = {
            "calls": len(calls), "calls_with_cost": len(billed),
            "known_cost_usd": str(sum(billed)) if billed else None,
            "monthly_runs_per_question": MONTHLY_RUNS[mode],
            "monthly_projection_usd": str(rate * 50 * MONTHLY_RUNS[mode]) if rate is not None else None,
        }
    return summary


def read_balance(client):
    response = httpx.get("https://api.dataforseo.com/v3/appendix/user_data",
                         headers=client._auth_header(), timeout=20)
    response.raise_for_status()
    envelope = response.json()
    task = envelope["tasks"][0]
    if envelope["status_code"] != 20000 or task["status_code"] != 20000:
        raise DataForSEOError("Balance unavailable")
    balance = Decimal(str(task["result"][0]["money"]["balance"]))
    if not balance.is_finite():
        raise ValueError("Invalid balance")
    return balance


def save_report(path, report):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(path)


def run_sample(
    client,
    questions,
    models,
    domain,
    output,
    limit,
    *,
    monthly_round=1,
    wait_seconds=0,
    standard_only=False,
    include_claude=False,
):
    modes = [
        mode
        for mode in MODES
        if (mode != "claude" or include_claude)
        and monthly_round <= MONTHLY_RUNS[mode]
        and (not standard_only or mode in STANDARD_RATES)
    ]
    report = {"pilot": "lk-sneakers", "recorded_at": datetime.now(timezone.utc).isoformat(),
              "monthly_round": monthly_round, "question_count": len(questions), "modes": modes,
              "budget_usd": str(limit), "calls": [], "balance_checks": [], "status": "RUNNING"}
    with output.open("x", encoding="utf-8") as file:
        json.dump(report, file)
    calls = report["calls"]
    spent = Decimal("0")

    def checkpoint():
        report["known_cost_usd"] = str(spent)
        report["costs_by_mode"] = summarize(calls)
        save_report(output, report)

    for mode in modes:
        try:
            balance = read_balance(client)
        except Exception as exc:
            report["balance_checks"].append({"mode": mode, "error": type(exc).__name__})
            report["status"] = "BALANCE_UNAVAILABLE"
            break
        report["balance_checks"].append({"mode": mode, "balance_usd": str(balance)})
        for question, tid in questions:
            minimum = STANDARD_RATES.get(mode, Decimal("0"))
            remaining = min(limit - spent, balance)
            if remaining <= 0 or remaining < minimum:
                report["status"] = "BUDGET_LIMIT" if limit - spent <= balance else "INSUFFICIENT_BALANCE"
                break
            row = collect(client, mode, question, tid, models, domain)
            calls.append(row)
            try:
                cost = Decimal(str(row["cost_usd"]))
                if not cost.is_finite() or cost < 0:
                    raise ValueError("Invalid charge")
            except (ArithmeticError, ValueError):
                report["status"] = "UNCONFIRMED_CHARGE"
                break
            spent += cost
            balance -= cost
            if spent >= limit:
                report["status"] = "BUDGET_LIMIT"
            checkpoint()
            if report["status"] != "RUNNING":
                break
        if report["status"] != "RUNNING":
            break
    checkpoint()
    if any(row.get("queue_state") == "PENDING" for row in calls):
        fetch_pending(client, report, output, domain, wait_seconds)
    report["status"] = finalized_status(report)
    checkpoint()
    return report["status"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--monthly-round", type=int, choices=range(1, 6), default=1,
                        help="Monthly cycle round (1–5). Claude is disabled by default unless --include-claude is set.")
    parser.add_argument("--include-claude", action="store_true",
                        help="Opt-in flag to include Claude Live surface (disabled by default).")
    parser.add_argument("--standard-only", action="store_true", help="Skip providers without configured Standard endpoints.")
    parser.add_argument("--fetch-pending", action="store_true",
                        help="Retrieve existing Standard tasks from the output file without submitting new ones.")
    parser.add_argument("--wait-seconds", type=int, default=0,
                        help="Polling window; zero makes one retrieval pass.")
    parser.add_argument("--budget-usd", type=Decimal, default=Decimal("0.80"))
    parser.add_argument("--claude-model", default="claude-haiku-4-5")
    parser.add_argument("--perplexity-model", default="sonar")
    parser.add_argument("--lk-domain", required=True, help="Domínio público da LK Sneakers, sem protocolo.")
    args = parser.parse_args()
    if not args.budget_usd.is_finite() or not 0 < args.budget_usd <= Decimal("0.80"):
        parser.error("--budget-usd must be positive and at most 0.80")
    if not args.output.name.endswith(".local.json"):
        parser.error("--output must end in .local.json")
    if args.wait_seconds < 0:
        parser.error("--wait-seconds must be non-negative")
    logging.disable(logging.CRITICAL)
    try:
        client = DataForSEOClient()
    except DataForSEOError:
        parser.exit(2, "Credenciais do DataForSEO indisponíveis. Nenhuma chamada executada.\n")
    if args.fetch_pending:
        try:
            report = json.loads(args.output.read_text(encoding="utf-8"))
            if report["pilot"] != "lk-sneakers" or "modes" not in report:
                raise ValueError("Invalid queue report")
        except (OSError, ValueError, KeyError):
            parser.exit(2, "Arquivo de fila inválido. Nenhuma tarefa enviada.\n")
        fetch_pending(client, report, args.output, args.lk_domain, args.wait_seconds)
        report["status"] = finalized_status(report)
        save_report(args.output, report)
        print(report["status"])
        sys.exit(0 if report["status"] in {"COMPLETE", "QUEUE_PENDING"} else 2)

    questions = [(question, key) for key, _, question in QUESTIONS]
    models = {"claude": args.claude_model, "perplexity": args.perplexity_model}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    status = run_sample(client, questions, models, args.lk_domain, args.output, args.budget_usd,
                        monthly_round=args.monthly_round, wait_seconds=args.wait_seconds,
                        standard_only=args.standard_only, include_claude=args.include_claude)
    print(status)
    if status not in {"COMPLETE", "QUEUE_PENDING"}:
        sys.exit(2)


if __name__ == "__main__":
    main()

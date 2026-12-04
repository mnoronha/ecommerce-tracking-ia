"""
Telegram Bot Webhook — Manual Optimizations Listener (Delivery 2).

POST /webhooks/telegram

Security & Authorization:
- If `TELEGRAM_WEBHOOK_SECRET` is configured, verifies the Telegram header
  `X-Telegram-Bot-Api-Secret-Token` with constant-time comparison (401 on mismatch).
- Only processes messages from authorized agency chats:
    1. `TELEGRAM_OPTIMIZATIONS_CHAT_ID` (dedicated supergroup or `chat_id:topic_id`
       forum topic) — ingests every non-bot text message automatically.
    2. Any authorized agency chat (`TELEGRAM_CHAT_ID` or `TELEGRAM_OPTIMIZATIONS_CHAT_ID`)
       when explicitly prefixed with `/otimizacao <cliente> | <texto>`.
- Ignores bot messages (`from.is_bot=True`) and unauthorized chats cleanly (HTTP 200
  so Telegram stops retrying).
- Never modifies ad campaigns or triggers external writes — only persists canonical
  `MANUAL` rows in `core_change_log` and replies with a short confirmation in-thread.
"""
from __future__ import annotations

import asyncio
import hmac
import logging
import re
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import APIRouter, Header, HTTPException, Request

from ..config import settings
from ..core.manual_optimizations import (
    ClientResolutionError,
    EmptyOptimizationTextError,
    format_telegram_confirmation,
    ingest_manual_optimization_text,
    strip_command_prefix,
)
from ..database import get_supabase
from ..services import telegram as telegram_service

logger = logging.getLogger(__name__)
router = APIRouter(tags=["webhooks"])

_OTIMIZACAO_CMD_RE = re.compile(
    r"^\s*/otimiza(?:cao|ção)(?:@[A-Za-z0-9_]+)?(?:\s+|$)",
    re.IGNORECASE,
)
_HELP_CMD_RE = re.compile(
    r"^\s*/(?:help|ajuda|start)(?:@[A-Za-z0-9_]+)?(?:\s+|$)",
    re.IGNORECASE,
)

_USAGE_REPLY = (
    "ℹ️ <b>Formato para registrar otimização:</b>\n"
    "<code>Cliente | Canal: o que foi feito e motivo</code>\n"
    "Ex.: <code>Dipua | Meta: subimos orçamento de Catálogo +20% e pausamos criativo 04 por fadiga</code>"
)

_CLIENT_NOT_FOUND_REPLY = (
    "⚠️ Não identifiquei o cliente na mensagem.\n"
    "Use o formato: <code>Cliente | Canal: ação realizada</code> "
    "(ex.: <code>Dipua | Meta: subimos orçamento +20%</code>)."
)


def parse_optimizations_target(
    raw_chat_id: Optional[str] = None,
    raw_thread_id: Optional[str] = None,
) -> tuple[Optional[str], Optional[int]]:
    """
    Parse `TELEGRAM_OPTIMIZATIONS_CHAT_ID` (supports `-1001234567890` or
    `-1001234567890:42` for supergroup + topic) and optional `TELEGRAM_OPTIMIZATIONS_THREAD_ID`.
    Returns `(chat_id_str, thread_id_int_or_None)`.
    """
    raw = (raw_chat_id if raw_chat_id is not None else settings.TELEGRAM_OPTIMIZATIONS_CHAT_ID or "").strip()
    thread_env = (raw_thread_id if raw_thread_id is not None else settings.TELEGRAM_OPTIMIZATIONS_THREAD_ID or "").strip()

    if not raw:
        return None, None

    chat_part = raw
    thread_part = thread_env
    if ":" in raw:
        left, right = raw.split(":", 1)
        chat_part = left.strip()
        if right.strip():
            thread_part = right.strip()

    thread_id: Optional[int] = None
    if thread_part:
        try:
            thread_id = int(thread_part)
        except ValueError:
            logger.warning("telegram_webhook: invalid thread id %r ignored", thread_part)
            thread_id = None

    return (chat_part or None), thread_id


def _authorized_agency_chats(opt_chat_id: Optional[str]) -> set[str]:
    chats: set[str] = set()
    ops_chat = (settings.TELEGRAM_CHAT_ID or "").strip()
    if ops_chat:
        chats.add(ops_chat.split(":", 1)[0].strip())
    if opt_chat_id:
        chats.add(opt_chat_id)
    return {c for c in chats if c}


def _extract_sender_label(message: dict[str, Any]) -> str:
    sender = message.get("from") or {}
    if not isinstance(sender, dict):
        return "telegram"
    username = (sender.get("username") or "").strip()
    if username:
        return f"@{username}"
    first = (sender.get("first_name") or "").strip()
    last = (sender.get("last_name") or "").strip()
    full = f"{first} {last}".strip()
    if full:
        return full
    user_id = sender.get("id")
    return f"telegram:{user_id}" if user_id is not None else "telegram"


def _extract_occurred_at(message: dict[str, Any]) -> datetime:
    raw_ts = message.get("date")
    if isinstance(raw_ts, (int, float)) and raw_ts > 0:
        try:
            return datetime.fromtimestamp(float(raw_ts), tz=timezone.utc)
        except Exception:
            pass
    return datetime.now(timezone.utc)


def _verify_webhook_secret(secret_header: Optional[str]) -> bool:
    expected = (settings.TELEGRAM_WEBHOOK_SECRET or "").strip()
    if not expected:
        return True
    provided = (secret_header or "").strip()
    if not provided:
        return False
    return hmac.compare_digest(provided, expected)


def process_telegram_update(
    update: dict[str, Any],
    *,
    db=None,
    send_reply_fn=None,
    use_llm: bool = True,
) -> dict[str, Any]:
    """
    Synchronous core handler for a Telegram Bot API update (invoked via
    `asyncio.to_thread` from the async FastAPI webhook route).
    """
    message = update.get("message")
    if not isinstance(message, dict):
        return {"ok": True, "ignored": True, "reason": "no_message"}

    sender = message.get("from") or {}
    if isinstance(sender, dict) and sender.get("is_bot"):
        return {"ok": True, "ignored": True, "reason": "bot_message"}

    chat = message.get("chat") or {}
    chat_id_raw = chat.get("id") if isinstance(chat, dict) else None
    if chat_id_raw is None:
        return {"ok": True, "ignored": True, "reason": "missing_chat_id"}

    chat_id_str = str(chat_id_raw).strip()
    message_id = message.get("message_id")
    message_thread_id = message.get("message_thread_id")
    raw_text = (message.get("text") or message.get("caption") or "").strip()
    if not raw_text:
        return {"ok": True, "ignored": True, "reason": "empty_text"}

    opt_chat_id, opt_thread_id = parse_optimizations_target()
    authorized_chats = _authorized_agency_chats(opt_chat_id)

    is_opt_chat = bool(
        opt_chat_id
        and chat_id_str == opt_chat_id
        and (opt_thread_id is None or (message_thread_id is not None and int(message_thread_id) == opt_thread_id))
    )
    is_authorized_chat = chat_id_str in authorized_chats
    is_otimizacao_cmd = bool(_OTIMIZACAO_CMD_RE.match(raw_text))

    if not is_opt_chat and not is_authorized_chat:
        logger.debug("telegram_webhook: ignoring unauthorized chat_id=%s", chat_id_str)
        return {"ok": True, "ignored": True, "reason": "unauthorized_chat"}

    reply_sender = send_reply_fn or telegram_service.send_message

    def _reply(reply_text: str) -> tuple[bool, dict[str, Any]]:
        return reply_sender(
            reply_text,
            chat_id=chat_id_str,
            reply_to_message_id=int(message_id) if message_id is not None else None,
            message_thread_id=int(message_thread_id) if message_thread_id is not None else None,
        )

    # In general authorized agency chat (not the dedicated optimizations channel),
    # only act on explicit `/otimizacao` commands.
    if not is_opt_chat:
        if not is_otimizacao_cmd:
            return {"ok": True, "ignored": True, "reason": "not_optimization_command"}
    else:
        # Inside dedicated optimizations group/topic: handle /help and ignore other /commands
        if _HELP_CMD_RE.match(raw_text):
            _reply(_USAGE_REPLY)
            return {"ok": True, "action": "help_replied"}
        if raw_text.startswith("/") and not is_otimizacao_cmd:
            return {"ok": True, "ignored": True, "reason": "unrelated_command"}

    cleaned_body = strip_command_prefix(raw_text) if is_otimizacao_cmd else raw_text
    if not cleaned_body:
        _reply(_USAGE_REPLY)
        return {"ok": True, "action": "usage_replied"}

    supabase_db = db if db is not None else get_supabase()
    reported_by = _extract_sender_label(message)
    occurred_at = _extract_occurred_at(message)
    idem_key = f"telegram:{chat_id_str}:{message_id}" if message_id is not None else None

    try:
        result = ingest_manual_optimization_text(
            supabase_db,
            cleaned_body,
            reported_by=reported_by,
            occurred_at=occurred_at,
            idempotency_key=idem_key,
            use_llm=use_llm,
        )
    except ClientResolutionError:
        _reply(_CLIENT_NOT_FOUND_REPLY)
        return {"ok": True, "ingested": False, "reason": "client_not_found"}
    except EmptyOptimizationTextError:
        _reply(_USAGE_REPLY)
        return {"ok": True, "ingested": False, "reason": "empty_optimization"}
    except Exception as exc:
        logger.exception("telegram_webhook: failed to ingest optimization: %s", exc)
        _reply("⚠️ Erro interno ao registrar a otimização. Tente novamente ou use a Noro Platform.")
        return {"ok": False, "ingested": False, "reason": "persistence_error"}

    confirmation = format_telegram_confirmation(result)
    sent_ok, send_detail = _reply(confirmation)

    return {
        "ok": True,
        "ingested": True,
        "deduplicated": result.deduplicated,
        "id": result.id,
        "client_id": result.client_id,
        "client_name": result.client_name,
        "channel": result.channel,
        "change_type": result.change_type,
        "reply_sent": sent_ok,
        "reply_detail": send_detail,
    }


@router.post(
    "/webhooks/telegram",
    summary="Telegram Bot webhook listener for manual optimizations",
)
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: Optional[str] = Header(
        default=None, alias="X-Telegram-Bot-Api-Secret-Token"
    ),
) -> dict[str, Any]:
    if not _verify_webhook_secret(x_telegram_bot_api_secret_token):
        raise HTTPException(status_code=401, detail="Invalid Telegram webhook secret")

    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Expected JSON object")

    return await asyncio.to_thread(process_telegram_update, payload)

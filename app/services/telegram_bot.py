"""Telegram-бот scaffolding для future «Тендер-радара».

Использует python-telegram-bot (установите: pip install python-telegram-bot).
Бот запускается в отдельном thread при наличии TELEGRAM_BOT_TOKEN.

Команды (future):
- /start — приветствие, показать меню
- /search <ключевые слова> — поиск закупок
- /watch <ключевые слова> — добавить в авто-поиск
- /unwatch <id> — удалить из авто-поиска
- /list — список отслеживаемых запросов
- /help — справка
"""
from __future__ import annotations

import logging
import os
import threading
from typing import Any

log = logging.getLogger(__name__)

_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
_bot_thread: threading.Thread | None = None


def _build_menu() -> dict[str, Any]:
    """Builds inline keyboard for /start."""
    return {
        "inline_keyboard": [
            [
                {"text": "Поиск закупок", "callback_data": "search"},
                {"text": "Мои тендеры", "callback_data": "pipeline"},
            ],
            [
                {"text": "Настройки", "callback_data": "settings"},
                {"text": "Помощь", "callback_data": "help"},
            ],
        ]
    }


def _send_message(chat_id: int, text: str, reply_markup: dict | None = None) -> None:
    """Send message via Telegram Bot API using httpx."""
    try:
        import httpx

        url = f"https://api.telegram.org/bot{_BOT_TOKEN}/sendMessage"
        payload: dict[str, Any] = {"chat_id": chat_id, "text": text, "parse_mode": "HTML"}
        if reply_markup:
            payload["reply_markup"] = reply_markup
        httpx.post(url, json=payload, timeout=15.0)
    except Exception as exc:
        log.warning("Telegram send_message failed: %s", exc)


def _handle_update(update: dict) -> None:
    """Process a single Telegram update."""
    msg = update.get("message") or {}
    chat = msg.get("chat") or {}
    chat_id = chat.get("id")
    text = (msg.get("text") or "").strip()
    if not chat_id or not text:
        return

    if text.startswith("/start"):
        _send_message(
            chat_id,
            "<b>МосПоставка помогатор</b>\n\n"
            "Я умею:\n"
            "• Искать закупки по ключевым словам\n"
            "• Показывать ваши тендеры\n"
            "• Уведомлять о новых закупках (soon)\n\n"
            "Выберите действие:",
            reply_markup=_build_menu(),
        )
    elif text.startswith("/help"):
        _send_message(
            chat_id,
            "<b>Команды:</b>\n"
            "/search <ключевые слова> — поиск закупок\n"
            "/watch <ключевые слова> — добавить в авто-поиск\n"
            "/list — отслеживаемые запросы\n"
            "/help — эта справка",
        )
    else:
        _send_message(
            chat_id,
            "Пока я понимаю только /start и /help.\n"
            "Поиск и уведомления — в разработке.",
        )


def _polling_loop() -> None:
    """Simple long-polling loop (runs in background thread)."""
    import time

    import httpx

    offset = 0
    log.info("Telegram bot polling started")
    while True:
        try:
            url = f"https://api.telegram.org/bot{_BOT_TOKEN}/getUpdates"
            resp = httpx.get(url, params={"offset": offset, "limit": 10}, timeout=30.0)
            data = resp.json()
            for upd in data.get("result", []):
                offset = upd["update_id"] + 1
                _handle_update(upd)
        except Exception as exc:
            log.warning("Telegram polling error: %s", exc)
        time.sleep(5)


def start_bot() -> None:
    """Start Telegram bot in background thread if token is set."""
    global _bot_thread
    if not _BOT_TOKEN:
        log.debug("TELEGRAM_BOT_TOKEN not set, skipping bot")
        return
    if _bot_thread is not None and _bot_thread.is_alive():
        return
    _bot_thread = threading.Thread(target=_polling_loop, daemon=True, name="tg-bot")
    _bot_thread.start()
    log.info("Telegram bot thread started")


def stop_bot() -> None:
    """Signal bot thread to stop (daemon, so it exits with main process)."""
    # Daemon thread exits automatically when main process exits.
    log.info("Telegram bot thread will stop with main process")

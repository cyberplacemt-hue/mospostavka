"""Клиент к GigaChat API (Сбер)."""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any

import httpx

_CA_BUNDLE = str(Path(__file__).resolve().parent.parent / "russian_ca_bundle.pem")

CLIENT_ID = os.getenv("GIGACHAT_CLIENT_ID", "").strip()
CLIENT_SECRET = os.getenv("GIGACHAT_CLIENT_SECRET", "").strip()
AUTH_KEY = os.getenv("GIGACHAT_AUTH_KEY", "").strip()
AUTH_URL = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"
API_URL = "https://gigachat.devices.sberbank.ru/api/v1/chat/completions"
DEFAULT_MODEL = "GigaChat"
TIMEOUT = 60.0

_cached_token: str = ""
_cached_token_time: float = 0.0
TOKEN_TTL = 1500.0
_token_lock = asyncio.Lock()

SYSTEM_PROMPT = """Ты — эксперт по госзакупкам в РФ (44-ФЗ и 223-ФЗ).
Специализация пользователя — поставки медицинского оборудования. Пользователь — ИП на АУСН.
Твоя задача — выдать структурированный JSON-разбор с вердиктом."""

USER_TEMPLATE = """Проанализируй следующий текст ТЗ/извещения. Верни СТРОГО валидный JSON.

Формат:
{{
  "verdict": "green|yellow|red",
  "verdict_reason": "1-2 предложения",
  "summary": "краткое резюме",
  "object": "что закупают",
  "ip_suitability": {{"suitable": true/false, "reason": "...", "blocking_issues": []}},
  "competition": {{"procedure_type": "...", "expected_participants": "...", "dumping_risk": "...", "comment": "..."}},
  "tz_traps": [{{"type": "...", "description": "...", "severity": "high|medium|low"}}],
  "key_requirements": ["..."],
  "penalties": {{"delivery_penalty": "...", "quality_penalty": "...", "other_penalties": "..."}},
  "delivery_assessment": {{"deadline": "...", "realistic": true/false, "comment": "..."}},
  "security_options": {{"bid_security": "...", "contract_security": "...", "guarantee_possible": true/false}},
  "deadlines": [{{"event": "...", "deadline": "..."}}],
  "risks": [{{"level": "high|medium|low", "title": "...", "description": "...", "recommendation": "..."}}],
  "checks": {{"needs_license": true/false, "license_type": "...", "needs_registry_rf": true/false, "registry_details": "...", "needs_experience": true/false, "experience_details": "...", "needs_smp": true/false}},
  "checklist": [{{"step": 1, "action": "...", "section": "...", "deadline": "..."}}],
  "documents_needed": ["..."],
  "draft_offer": "..."
}}

Текст ТЗ:
---
{text}
---"""

log = logging.getLogger(__name__)


class AIError(RuntimeError):
    pass


def heuristic_fallback(text: str) -> dict[str, Any]:
    lower = text.lower()
    risks = []
    if "лиценз" in lower:
        risks.append({"level": "high", "title": "Требуется лицензия", "description": "В тексте упомянута лицензия.", "recommendation": "Проверьте наличие."})
    if "регистрационное удостоверение" in lower or re.search(r'\bру\b', lower) or "росздравнадзор" in lower:
        risks.append({"level": "high", "title": "Регистрационное удостоверение", "description": "Требуется РУ.", "recommendation": "Указать номер РУ."})
    if "пп 616" in lower or "пп 617" in lower or "национальный режим" in lower:
        risks.append({"level": "medium", "title": "Национальный режим", "description": "ПП 616/617.", "recommendation": "Подтвердить происхождение."})
    return {
        "verdict": "yellow",
        "verdict_reason": "AI-разбор недоступен.",
        "summary": "AI-разбор недоступен. Показаны базовые эвристические подсказки.",
        "object": "—",
        "ip_suitability": {"suitable": True, "reason": "Не проверено", "blocking_issues": []},
        "competition": {"procedure_type": "—", "expected_participants": "—", "dumping_risk": "—", "comment": ""},
        "tz_traps": [],
        "key_requirements": [],
        "penalties": {"delivery_penalty": "", "quality_penalty": "", "other_penalties": ""},
        "delivery_assessment": {"deadline": "", "realistic": True, "comment": ""},
        "security_options": {"bid_security": "", "contract_security": "", "guarantee_possible": True},
        "documents_needed": [],
        "deadlines": [],
        "risks": risks or [{"level": "low", "title": "Включите AI-разбор", "description": "Задайте ключи GigaChat.", "recommendation": "https://developers.sber.ru/giga-chat/"}],
        "checks": {"needs_license": False, "license_type": "", "needs_registry_rf": False, "registry_details": "", "needs_experience": False, "experience_details": "", "needs_smp": False},
        "checklist": [],
        "draft_offer": "",
        "_fallback": True,
    }


def _extract_json(content: str) -> dict[str, Any]:
    content = content.strip()
    if content.startswith("```"):
        content = re.sub(r"^```[a-zA-Z]*\n", "", content)
        content = content.rstrip("` \n")
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        pass
    match = re.search(r"\{.*\}", content, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(0))
        except json.JSONDecodeError:
            pass
    raise AIError("Не удалось извлечь JSON из ответа GigaChat")


async def _get_access_token() -> str:
    global _cached_token, _cached_token_time

    async with _token_lock:
        if _cached_token and (time.monotonic() - _cached_token_time) < TOKEN_TTL:
            return _cached_token

        auth_key = AUTH_KEY or os.getenv("GIGACHAT_AUTH_KEY", "").strip()
        cid = CLIENT_ID or os.getenv("GIGACHAT_CLIENT_ID", "").strip()
        csec = CLIENT_SECRET or os.getenv("GIGACHAT_CLIENT_SECRET", "").strip()

        if not auth_key and (not cid or not csec):
            return ""

        if auth_key:
            basic_header = auth_key
        else:
            basic_header = base64.b64encode(f"{cid}:{csec}".encode()).decode()

        headers = {
            "Authorization": f"Basic {basic_header}",
            "RqUID": str(uuid.uuid4()),
            "Content-Type": "application/x-www-form-urlencoded",
        }
        body = {"scope": "GIGACHAT_API_PERS"}

        try:
            async with httpx.AsyncClient(timeout=15.0, verify=_CA_BUNDLE) as client:
                resp = await client.post(AUTH_URL, data=body, headers=headers)
            if resp.status_code != 200:
                log.warning("GigaChat auth %s", resp.status_code)
                return ""
            data = resp.json()
            token = data.get("access_token", "")
            if token:
                _cached_token = token
                _cached_token_time = time.monotonic()
            return token
        except Exception as exc:
            log.warning("GigaChat auth error: %s", exc)
            return ""


async def analyze_tz(text: str, *, model: str = DEFAULT_MODEL) -> dict[str, Any]:
    token = await _get_access_token()
    if not token:
        return heuristic_fallback(text)

    snippet = text[:24000]
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": USER_TEMPLATE.format(text=snippet)},
        ],
        "temperature": 0.2,
        "max_tokens": 8192,
    }
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT, verify=_CA_BUNDLE) as client:
                resp = await client.post(API_URL, json=body, headers=headers)
        except (httpx.ReadError, httpx.ConnectError, httpx.ReadTimeout) as exc:
            log.warning("GigaChat: retryable error (попытка %d/3) — %s", attempt + 1, exc)
            last_exc = exc
            continue
        except httpx.HTTPError as exc:
            log.warning("GigaChat: сетевая ошибка — %s (fallback)", exc)
            return heuristic_fallback(text)
        if resp.status_code == 401:
            _cached_token = ""
            _cached_token_time = 0.0
            token = await _get_access_token()
            if not token:
                return heuristic_fallback(text)
            headers["Authorization"] = f"Bearer {token}"
            continue
        if resp.status_code != 200:
            log.warning("GigaChat API %s (fallback)", resp.status_code)
            return heuristic_fallback(text)
        try:
            data = resp.json()
        except Exception:
            log.warning("GigaChat: невалидный JSON в ответе (fallback)")
            return heuristic_fallback(text)
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError):
            log.warning("Неожиданный формат ответа GigaChat (fallback)")
            return heuristic_fallback(text)
        return _extract_json(content)
    log.warning("GigaChat недоступен после 3 попыток: %s (fallback)", last_exc)
    return heuristic_fallback(text)


def update_keys(auth_key: str, client_id: str, client_secret: str) -> None:
    global AUTH_KEY, CLIENT_ID, CLIENT_SECRET, _cached_token, _cached_token_time
    AUTH_KEY = auth_key
    CLIENT_ID = client_id
    CLIENT_SECRET = client_secret
    _cached_token = ""
    _cached_token_time = 0.0

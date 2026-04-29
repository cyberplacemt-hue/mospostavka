"""Клиент к Groq Cloud (бесплатный API на Llama 3.3 70B).

Получить ключ: https://console.groq.com/keys (бесплатно, без карты).
Free-tier лимит: 30 RPM, 1000 запросов/день на Llama 3.3 70B — с запасом.

Если ключ не задан, возвращаем структурированную «эвристическую» заглушку,
чтобы интерфейс оставался работоспособным для демонстрации.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from typing import Any

import httpx

GROQ_URL = os.getenv("GROQ_BASE_URL", "https://api.groq.com").rstrip("/") + "/openai/v1/chat/completions"
DEFAULT_MODEL = "llama-3.3-70b-versatile"
TIMEOUT = 120.0

SYSTEM_PROMPT = """Ты — эксперт по госзакупкам в РФ (44-ФЗ и 223-ФЗ).
Специализация пользователя — поставки медицинского оборудования (аптечки, медицинские
тренажёры, анатомические демонстрационные модели). Пользователь — ИП на АУСН.
Тебе дают текст технического задания (ТЗ) или извещения о закупке.
Твоя задача — выдать структурированный JSON-разбор."""

USER_TEMPLATE = """Проанализируй следующий текст ТЗ/извещения. Верни СТРОГО валидный JSON
в указанном формате (без пояснений вне JSON).

Формат:
{{
  "summary": "краткое резюме закупки в 2-3 предложениях",
  "object": "что закупают (предмет)",
  "key_requirements": ["требование 1", "требование 2", ...],
  "documents_needed": ["документ 1 для заявки", ...],
  "deadlines": [{{"event": "что", "deadline": "когда (дословно из текста)"}}],
  "risks": [
    {{
      "level": "high|medium|low",
      "title": "коротко",
      "description": "что именно подозрительно или опасно",
      "recommendation": "что делать"
    }}
  ],
  "checks": {{
    "needs_license": true/false,
    "needs_registry_rf": true/false,
    "needs_experience": true/false,
    "experience_details": "если есть — описание",
    "needs_smp": true/false
  }},
  "draft_offer": "черновик коммерческого предложения от поставщика на 4-6 предложений"
}}

Особое внимание удели:
- скрытым требованиям к опыту, лицензиям (мед.деятельность, РУ Росздравнадзора),
  регистрационным удостоверениям на медизделия;
- требованиям ПП-616/ПП-617/ПП-878 (национальный режим, реестр росс./евразийский);
- срокам поставки и штрафам за просрочку;
- размеру обеспечения заявки и контракта;
- скрытому укрупнению лотов и нерыночным требованиям к товару;
- требованиям СМП (субъекты малого предпринимательства).

Текст ТЗ:
---
{text}
---"""


log = logging.getLogger(__name__)


class GroqError(RuntimeError):
    pass


class AIError(RuntimeError):
    pass


_token_lock = asyncio.Lock()


def heuristic_fallback(text: str) -> dict[str, Any]:
    lower = text.lower()
    risks = []
    if "лиценз" in lower:
        risks.append({
            "level": "high",
            "title": "Требуется лицензия",
            "description": "В тексте упомянута лицензия — проверьте, есть ли у вас.",
            "recommendation": "Запросить копию выписки из реестра лицензий или отказаться от участия.",
        })
    if "регистрационное удостоверение" in lower or re.search(r'\bру\b', lower) or "росздравнадзор" in lower:
        risks.append({
            "level": "high",
            "title": "Регистрационное удостоверение Росздравнадзора",
            "description": "Поставка медизделия требует РУ. Проверьте наличие у производителя.",
            "recommendation": "Указать номер РУ в заявке и приложить копию.",
        })
    if "пп 616" in lower or "пп 617" in lower or "национальный режим" in lower:
        risks.append({
            "level": "medium",
            "title": "Национальный режим / запреты на иностранное",
            "description": "ПП 616/617 ограничивает закупки иностранного. Нужны товары из реестра РФ/ЕАЭС.",
            "recommendation": "Подтвердить происхождение из реестра промышленной продукции.",
        })
    return {
        "summary": "AI-разбор недоступен (нет GROQ_API_KEY). Показаны базовые эвристические подсказки.",
        "object": "—",
        "key_requirements": [],
        "documents_needed": [],
        "deadlines": [],
        "risks": risks or [{
            "level": "low",
            "title": "Включите AI-разбор",
            "description": "Получите бесплатный ключ Groq и задайте переменную окружения GROQ_API_KEY.",
            "recommendation": "https://console.groq.com/keys",
        }],
        "checks": {
            "needs_license": None,
            "needs_registry_rf": None,
            "needs_experience": None,
            "experience_details": "",
            "needs_smp": None,
        },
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
        match = re.search(r"\{.*\}", content, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(0))
            except json.JSONDecodeError:
                raise AIError(f"Не удалось распарсить JSON от AI: {match.group(0)[:200]}")
        raise AIError("AI вернул ответ без JSON")


def update_keys(api_key: str | None = None, base_url: str | None = None) -> None:
    global GROQ_URL
    if base_url:
        GROQ_URL = base_url.rstrip("/") + "/openai/v1/chat/completions"
    if api_key:
        os.environ["GROQ_API_KEY"] = api_key


async def analyze_tz(text: str, *, model: str = DEFAULT_MODEL) -> dict[str, Any]:
    async with _token_lock:
        api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not api_key:
        return heuristic_fallback(text)

    snippet = text[:24000]
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": USER_TEMPLATE.format(text=snippet)},
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0.2,
        "max_tokens": 4096,
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    last_exc = None
    for attempt in range(3):
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT) as client:
                resp = await client.post(GROQ_URL, json=body, headers=headers)
        except httpx.ReadError as exc:
            log.warning("Groq: ReadError (попытка %d/3) — %s", attempt + 1, exc)
            last_exc = exc
            continue
        except httpx.HTTPError as exc:
            log.warning("Groq: сетевая ошибка — %s (fallback)", exc)
            return heuristic_fallback(text)
        if resp.status_code != 200:
            log.warning("Groq API %s: %s (fallback)", resp.status_code, resp.text[:300])
            return heuristic_fallback(text)
        try:
            data = resp.json()
        except Exception as exc:
            log.warning("Groq: не удалось распарсить ответ: %s (fallback)", exc)
            return heuristic_fallback(text)
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError) as exc:
            log.warning("Неожиданный ответ Groq: %s (fallback)", data)
            return heuristic_fallback(text)
        return _extract_json(content)
    log.warning("Groq недоступен после 3 попыток: %s (fallback)", last_exc)
    return heuristic_fallback(text)

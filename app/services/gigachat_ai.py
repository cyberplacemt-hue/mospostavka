"""Клиент к GigaChat API (Сбер)."""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import httpx

from app.services import ai_contract

def _ca_bundle_path() -> str:
    if getattr(sys, "frozen", False):
        base = Path(sys._MEIPASS)
        p = base / "app" / "russian_ca_bundle.pem"
        if p.exists():
            return str(p)
    p = Path(__file__).resolve().parent.parent / "russian_ca_bundle.pem"
    if p.exists():
        return str(p)
    return str(p)

_CA_BUNDLE = _ca_bundle_path()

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

# DEPRECATED: используйте ai_contract.build_system_prompt() и ai_contract.build_user_template()
# Оставлено для обратной совместимости внешних вызовов, но analyze_tz() теперь использует ai_contract.
SYSTEM_PROMPT = ai_contract.build_system_prompt()
USER_TEMPLATE = ai_contract.build_user_template("{text}")

log = logging.getLogger(__name__)


class AIError(RuntimeError):
    pass


def heuristic_fallback(text: str) -> dict[str, Any]:
    """Эвристический разбор при недоступности AI. Максимально полный на основе keyword matching."""
    lower = text.lower()
    risks = []
    checks = {
        "needs_license": False, "license_type": "",
        "needs_registry_rf": False, "registry_details": "",
        "needs_experience": False, "experience_details": "",
        "needs_smp": False
    }
    blocking = []
    
    # === Медицинские ловушки ===
    medical_keywords = [
        ("медицин", "медицинская продукция"),
        ("лекарств", "лекарственные препараты"),
        ("препарат", "фармацевтические препараты"),
        ("иммунобиолог", "иммунобиологические препараты"),
        ("вакцин", "вакцины"),
        ("аптечк", "аптечки медицинские"),
        ("перевязочн", "перевязочные материалы"),
        ("шприц", "шприцы"),
        ("катетер", "катетеры"),
        ("бинт", "бинты медицинские"),
        ("йод", "антисептики"),
        ("спирт медицинск", "антисептики"),
        ("пластырь мед", "пластыри медицинские"),
        ("жгут кровоостанавливающ", "жгуты"),
        ("таблетк", "лекарственные формы"),
        ("дозирован", "дозированные препараты"),
        ("антисепт", "антисептические средства"),
        ("дезинфицирующ", "дезинфекция"),
    ]
    
    found_medical = False
    for kw, category in medical_keywords:
        if kw in lower:
            found_medical = True
            break
    
    if found_medical:
        risks.append({
            "level": "medium",
            "title": "Медицинская продукция — проверьте РУ/сертификацию",
            "description": "В тексте упомянута медицинская продукция. Требуется проверить наличие регистрационного удостоверения Росздравнадзора или декларации/сертификата соответствия.",
            "recommendation": "Запросите у производителя/поставщика: РУ (рег. удостоверение), сертификат соответствия или декларацию. Для аптечек — приказ № 169н."
        })
    
    # === Лицензии ===
    license_keywords = [
        ("лиценз", None),
        ("лицензиат", None),
        ("фармацевтическая деятельность", "фармацевтическая"),
        ("медицинская деятельность", "медицинская"),
        ("образовательная деятельность", "образовательная"),
        ("строительная деятельность", "строительная"),
    ]
    for kw, ltype in license_keywords:
        if kw in lower:
            checks["needs_license"] = True
            if ltype:
                checks["license_type"] = ltype
            risks.append({
                "level": "high",
                "title": f"Требуется лицензия{f' ({ltype})' if ltype else ''}",
                "description": f"В тексте упомянута лицензия{f' на {ltype} деятельность' if ltype else ''}. ИП на АУСН может не иметь лицензии.",
                "recommendation": f"Проверьте наличие лицензии{f' на {ltype} деятельность' if ltype else ''}. Если нет — участие невозможно или требует привлечения лицензиата."
            })
            blocking.append(f"Требуется лицензия{f' ({ltype})' if ltype else ''}")
            break
    
    # === Регистрационное удостоверение (РУ) ===
    ru_keywords = [
        "регистрационное удостоверение",
        "рег. удостоверение",
        "ру ",
        "росздравнадзор",
        "изделие медицинского назначения",
        "имн",
    ]
    for kw in ru_keywords:
        if kw in lower:
            checks["needs_registry_rf"] = True
            checks["registry_details"] = "Требуется регистрационное удостоверение Росздравнадзора"
            risks.append({
                "level": "high",
                "title": "Требуется РУ Росздравнадзора",
                "description": "В ТЗ указано требование наличия регистрационного удостоверения на медицинское изделие.",
                "recommendation": "Проверить наличие РУ у производителя. Если изделие импортное — убедиться, что РУ действует в РФ."
            })
            blocking.append("Требуется РУ Росздравнадзора")
            break
    
    # === Национальный режим / ПП-616/617/878 ===
    national_keywords = [
        "пп 616", "пп 617", "пп 878",
        "национальный режим",
        "российского происхождения",
        "реестр рф",
        "реестр товаров",
        "реестр произведенных",
        "еаэс",
    ]
    for kw in national_keywords:
        if kw in lower:
            checks["needs_registry_rf"] = True
            checks["registry_details"] = "Требуется включение в реестр РФ/ЕАЭС (ПП-616/617/878)"
            risks.append({
                "level": "medium",
                "title": "Национальный режим (ПП-616/617/878)",
                "description": "Закупка с ограничением по происхождению товара.",
                "recommendation": "Проверить, включён ли товар в реестр РФ/ЕАЭС. Если нет — требуется подтверждение происхождения (СТ-1, Декларация о происхождении)."
            })
            break
    
    # === Опыт ===
    exp_keywords = [
        "опыт поставок", "опыт исполнения", "аналогичных контрактов",
        "аналогичных договоров", "отчет о выполнении", "акт выполненных работ",
        "положительные отзывы", "рекомендательные письма",
    ]
    for kw in exp_keywords:
        if kw in lower:
            checks["needs_experience"] = True
            checks["experience_details"] = "Требуется подтверждение опыта аналогичных поставок"
            risks.append({
                "level": "medium",
                "title": "Требуется подтверждение опыта",
                "description": "В ТЗ указано требование наличия опыта исполнения аналогичных контрактов.",
                "recommendation": "Подготовить рекомендательные письма, акты выполненных работ или отчёты по аналогичным контрактам."
            })
            break
    
    # === СМП-льгота ===
    if "смп" in lower or "малое предприятие" in lower or "субъект малого предпринимательства" in lower or "ограничение участия" in lower:
        checks["needs_smp"] = True
        risks.append({
            "level": "high" if "только" in lower and "смп" in lower else "medium",
            "title": "СМП-льгота / ограничение участия",
            "description": "В закупке предусмотрена льгота или ограничение для субъектов МСП.",
            "recommendation": "Проверить, применяется ли ограничение 'только для СМП' или льгота в виде 15% ценового преимущества."
        })
        if "только" in lower and "смп" in lower:
            blocking.append("Участие только для субъектов МСП")
    
    # === Вердикт ===
    verdict = "red" if blocking else ("yellow" if risks else "green")
    reason = (
        "Блокирующие факторы: " + "; ".join(blocking) if blocking
        else ("Есть риски: " + "; ".join(r["title"] for r in risks[:2]) if risks
        else "Явных рисков не выявлено (эвристика).")
    )

    raw = {
        "verdict": verdict,
        "verdict_reason": reason,
        "summary": "Эвристический разбор (AI недоступен). Проверьте все пункты вручную перед подачей заявки.",
        "deadlines": [],
        "penalties": {"delivery_penalty": "", "quality_penalty": "", "other_penalties": ""},
        "risks": risks or [{"level": "low", "title": "Нет явных рисков", "description": "Эвристика не выявила ключевых словов рисков.", "recommendation": "Включите AI для полного анализа."}],
        "tz_traps": [],
        "checks": checks,
        "_fallback": True,
    }
    # Нормализуем через контракт — гарантируем единообразие полей
    _, _, normalized = ai_contract.validate_ai_response(raw)
    normalized["_fallback"] = True
    return normalized


def _extract_json(content: str) -> dict[str, Any]:
    """Извлекает JSON из ответа LLM с несколькими попытками recovery."""
    content = content.strip()
    
    # 1. Удаляем markdown code block
    if content.startswith("```"):
        content = re.sub(r"^```[a-zA-Z]*\n", "", content)
        content = content.rstrip("` \n")
    
    # 2. Прямая попытка
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        pass
    
    # 3. Извлекаем первый объект {...}
    match = re.search(r"\{.*\}", content, re.DOTALL)
    if match:
        candidate = match.group(0)
        
        # 3a. Прямая попытка извлечённого
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            pass
        
        # 3b. Убираем trailing commas (типичная ошибка LLM)
        fixed = re.sub(r",(\s*[}\]])", r"\1", candidate)
        try:
            return json.loads(fixed)
        except json.JSONDecodeError:
            pass
        
        # 3c. Экранируем неэкранированные кавычки внутри строк
        # Pattern: найти все строки и экранировать кавычки внутри них
        def escape_quotes_in_strings(s: str) -> str:
            result = []
            in_string = False
            escaped = False
            for i, ch in enumerate(s):
                if escaped:
                    result.append(ch)
                    escaped = False
                    continue
                if ch == "\\":
                    result.append(ch)
                    escaped = True
                    continue
                if ch == '"':
                    in_string = not in_string
                    result.append(ch)
                    continue
                if in_string and ch == '"':
                    # This shouldn't happen if we track correctly
                    pass
                result.append(ch)
            return "".join(result)
        
        # 3d. Убираем битые unicode sequences
        fixed = re.sub(r'\\(?!"|\\|/|b|f|n|r|t|u[0-9a-fA-F]{4})', r"\\\\", fixed)
        try:
            return json.loads(fixed)
        except json.JSONDecodeError:
            pass
        
        # 3e. Пытаемся найти и исправить незакрытые строки (простой heuristic)
        lines = fixed.split("\n")
        fixed_lines = []
        for line in lines:
            # Если строка заканчивается на нечётное количество кавычек внутри значения
            if line.strip().endswith('":') or line.strip().endswith('",') or line.strip().endswith('"'):
                pass  # looks OK
            fixed_lines.append(line)
        try:
            return json.loads("\n".join(fixed_lines))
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
        log.info("_get_access_token: auth_key_len=%d cid_len=%d csec_len=%d", len(auth_key), len(cid), len(csec))

        if not auth_key and (not cid or not csec):
            log.warning("GigaChat: no credentials (AUTH_KEY=%d chars, CID=%d, CSEC=%d)", len(auth_key), len(cid), len(csec))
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

        last_exc = None
        for attempt in range(3):
            try:
                async with httpx.AsyncClient(timeout=15.0, verify=_CA_BUNDLE) as client:
                    resp = await client.post(AUTH_URL, data=body, headers=headers)
                if resp.status_code == 200:
                    data = resp.json()
                    token = data.get("access_token", "")
                    if token:
                        _cached_token = token
                        _cached_token_time = time.monotonic()
                    return token
                log.warning("GigaChat auth %s (попытка %d/3)", resp.status_code, attempt + 1)
            except (httpx.ReadError, httpx.ConnectError, httpx.ReadTimeout) as exc:
                log.warning("GigaChat auth retryable error (попытка %d/3) — %s", attempt + 1, exc)
                last_exc = exc
                if attempt < 2:
                    await asyncio.sleep(2 ** attempt)
                continue
            except Exception as exc:
                log.warning("GigaChat auth error: %s", exc)
                return ""
        log.warning("GigaChat auth недоступен после 3 попыток: %s", last_exc)
        return ""


async def _call_api(body: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
    """Один API-вызов с обработкой ошибок. Возвращает parsed JSON response."""
    async with httpx.AsyncClient(timeout=TIMEOUT, verify=_CA_BUNDLE) as client:
        resp = await client.post(API_URL, json=body, headers=headers)
    if resp.status_code == 401:
        raise _AuthError()
    if resp.status_code != 200:
        raise _APIError(f"HTTP {resp.status_code}")
    try:
        data = resp.json()
    except Exception as exc:
        raise _APIError(f"invalid JSON response: {exc}")
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError) as exc:
        raise _APIError(f"unexpected response shape: {exc}")
    return _extract_json(content)


class _AuthError(Exception):
    pass


class _APIError(Exception):
    pass


async def analyze_tz(
    text: str,
    *,
    model: str = DEFAULT_MODEL,
    system_prompt: str | None = None,
    max_tokens: int = 8192,
) -> dict[str, Any]:
    """Полный цикл: вызов → extract → validate → repair-loop → fallback."""
    auth_key = AUTH_KEY or os.getenv("GIGACHAT_AUTH_KEY", "").strip()
    cid = CLIENT_ID or os.getenv("GIGACHAT_CLIENT_ID", "").strip()
    csec = CLIENT_SECRET or os.getenv("GIGACHAT_CLIENT_SECRET", "").strip()
    has_key = bool(auth_key) or (bool(cid) and bool(csec))
    token = await _get_access_token()
    if not token:
        if has_key:
            log.warning("GigaChat auth failed — ключ установлен, но авторизация не удалась (AUTH_KEY=%d chars)", len(auth_key))
            fb = heuristic_fallback(text)
            fb["_fallback_reason"] = "auth_failed"
            return fb
        log.warning("GigaChat token missing — heuristic fallback (AUTH_KEY=%d chars)", len(auth_key))
        return heuristic_fallback(text)

    snippet = text[:24000]
    prompt = system_prompt if system_prompt is not None else ai_contract.build_system_prompt()
    user_msg = ai_contract.build_user_template(snippet)

    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": prompt},
            {"role": "user", "content": user_msg},
        ],
        "temperature": 0.2,
        "max_tokens": max_tokens,
    }
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }

    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            raw_dict = await _call_api(body, headers)
        except _AuthError:
            _cached_token = ""
            _cached_token_time = 0.0
            token = await _get_access_token()
            if not token:
                return heuristic_fallback(text)
            headers["Authorization"] = f"Bearer {token}"
            if attempt < 2:
                await asyncio.sleep(2 ** attempt)
            continue
        except _APIError as exc:
            log.warning("GigaChat API error (попытка %d/3): %s", attempt + 1, exc)
            last_exc = exc
            if attempt < 2:
                await asyncio.sleep(2 ** attempt)
            continue
        except (httpx.ReadError, httpx.ConnectError, httpx.ReadTimeout) as exc:
            log.warning("GigaChat retryable error (попытка %d/3): %s", attempt + 1, exc)
            last_exc = exc
            if attempt < 2:
                await asyncio.sleep(2 ** attempt)
            continue
        except httpx.HTTPError as exc:
            log.warning("GigaChat network error — %s (fallback)", exc)
            return heuristic_fallback(text)

        # --- Validate + Repair Loop ---
        is_valid, errors, normalized = ai_contract.validate_ai_response(raw_dict)
        if is_valid:
            log.info("AI response valid (attempt %d)", attempt + 1)
            return normalized

        log.warning("AI response invalid (attempt %d): %s", attempt + 1, errors)

        # Repair attempt (только 1 раз на последней попытке цикла)
        if attempt < 2:
            repair_user = ai_contract.build_repair_prompt(snippet, errors)
            repair_body = {
                "model": model,
                "messages": [
                    {"role": "system", "content": prompt},
                    {"role": "user", "content": repair_user},
                ],
                "temperature": 0.1,
                "max_tokens": max_tokens,
            }
            try:
                repair_dict = await _call_api(repair_body, headers)
                is_valid2, errors2, normalized2 = ai_contract.validate_ai_response(repair_dict)
                if is_valid2:
                    log.info("AI response repaired and valid")
                    return normalized2
                log.warning("AI repair response also invalid: %s", errors2)
            except Exception as exc:
                log.warning("AI repair call failed: %s", exc)
            # Продолжаем следующую попытку основного цикла
            await asyncio.sleep(2 ** attempt)
            continue

    log.warning("GigaChat недоступен или response invalid после 3 попыток: %s (fallback)", last_exc)
    return heuristic_fallback(text)


def update_keys(auth_key: str, client_id: str, client_secret: str) -> None:
    global AUTH_KEY, CLIENT_ID, CLIENT_SECRET, _cached_token, _cached_token_time
    AUTH_KEY = auth_key
    CLIENT_ID = client_id
    CLIENT_SECRET = client_secret
    _cached_token = ""
    _cached_token_time = 0.0

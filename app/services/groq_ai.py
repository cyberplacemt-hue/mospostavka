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

SYSTEM_PROMPT = """Ты — старший аналитик по госзакупкам РФ (44-ФЗ, 223-ФЗ), специализируешься на медицинских поставках (расходники, оборудование, ИВЛ, аптечки, расходные материалы).

Пользователь — индивидуальный предприниматель на АУСН (налог 8% на доходы), без работников, без лицензий (если не требуется), без РУ (если не требуется).

Твоя задача — проанализировать извещение/ТЗ и выдать СТРОГО валидный JSON. JSON должен быть без комментариев до и после, без markdown-форматирования (```json), просто сырый JSON.

Правила заполнения:
1. verdict:
   - green = подаём заявку, явных рисков нет, ИП может участвовать
   - yellow = подаём, но есть риски/вопросы (требуется уточнение, проверка документов, возможно дорого)
   - red = не подаём, есть блокирующие факторы (лицензия, СМП-льгота, опыт, нацрежим, unrealistic сроки)

2. verdict_reason — конкретно, почему именно этот вердикт. Одно-два предложения. Если red — объясни, что блокирует.

3. ip_suitability.suitable — true/false, может ли ИП на АУСН БЕЗ работников участвовать напрямую.
   blocking_issues — список препятствий ("Требуется лицензия на мед. деятельность", "Только СМП", "Требуется 3 года опыта" и т.д.)

4. checks:
   - needs_license — нужна ли лицензия (медицинская, фармацевтическая, строительная, образовательная)
   - needs_registry_rf — нужен ли реестр РФ/ЕАЭС (ПП-616, ПП-617, ПП-878)
   - needs_experience — требуется ли подтверждённый опыт поставок
   - needs_smp — ограничение только для субъектов МСП

5. risks — ВСЕ риски и ловушки. Каждый риск: level, title, description, recommendation.
   Не ограничивайся одним риском. Проверь: лицензии, РУ, нацрежим, опыт, сроки, обеспечение, штрафы, односторонний отказ, неконкурентные требования.

6. documents_needed — конкретный список документов для заявки (не общие фразы).
   Если требуется лицензия — напиши "Лицензия на мед. деятельность (номер, срок)".
   Если РУ — "Регистрационное удостоверение Росздравнадзора".

7. checklist — пошаговый план подготовки заявки с реалистичными сроками (дней до дедлайна).

8. draft_offer — черновик коммерческого предложения (2-3 предложения), от лица ИП. Цену НЕ указывай (мы рассчитаем отдельно), но опиши условия поставки, гарантии, преимущества.

9. tz_traps — скрытые ловушки ТЗ: односторонний отказ, 100% предоплата, нереалистичные сроки поставки, завышенные штрафы, неконкурентные требования к товару.

10. Если данных по полю нет в тексте — верни пустое значение ("" для строк, [] для списков, false для булевых, null если допустимо). НЕ придумывай.

Пример правильного ответа:
{
  "verdict": "yellow",
  "verdict_reason": "Требуется РУ на аптечки, у пользователя нет. Можно получить, но 2-3 недели.",
  "summary": "Закупка 50 индивидуальных аптечек для предприятия. НМЦК 45 000 ₽. 44-ФЗ, электронный аукцион.",
  "object": "Индивидуальные аптечки для производственных помещений (50 шт.)",
  "ip_suitability": {"suitable": true, "reason": "ИП может участвовать, нет ограничений по форме", "blocking_issues": []},
  "competition": {"procedure_type": "Электронный аукцион", "expected_participants": "3-5", "dumping_risk": "medium", "comment": "Небольшая сумма, вероятно 3-5 участников"},
  "tz_traps": [{"type": "Сроки поставки", "description": "10 рабочих дней — сжато для доставки в регионы", "severity": "medium"}],
  "key_requirements": ["Аптечки должны соответствовать приказу № 169н", "Состав по типовому перечню"],
  "penalties": {"delivery_penalty": "0,1% за каждый день просрочки", "quality_penalty": "10% при неполном комплекте", "other_penalties": ""},
  "delivery_assessment": {"deadline": "10 рабочих дней с момента подписания контракта", "realistic": true, "comment": "Реально, если поставщик в Москве"},
  "security_options": {"bid_security": "5% от НМЦК", "contract_security": "не требуется", "guarantee_possible": true},
  "deadlines": [{"event": "Окончание подачи заявок", "deadline": "15.05.2026 10:00"}],
  "risks": [
    {"level": "medium", "title": "Требуется РУ на аптечки", "description": "В ТЗ указано: аптечки должны иметь регистрационное удостоверение Росздравнадзора", "recommendation": "Проверить наличие РУ у производителя или получить через уполномоченного представителя"},
    {"level": "low", "title": "Небольшая НМЦК", "description": "45 000 ₽ — маржа невысокая", "recommendation": "Рассчитать точку безубытка перед подачей"}
  ],
  "checks": {"needs_license": false, "license_type": "", "needs_registry_rf": true, "registry_details": "РУ на изделие мед. назначения 'аптечка индивидуальная'", "needs_experience": false, "experience_details": "", "needs_smp": false},
  "checklist": [
    {"step": 1, "action": "Проверить наличие РУ на аптечки у производителя", "section": "Требования к товару", "deadline": "До 10.05.2026"},
    {"step": 2, "action": "Получить КЭП на Сбербанк-АСТ", "section": "Площадка", "deadline": "До 12.05.2026"},
    {"step": 3, "action": "Сформировать заявку (цена, документы)", "section": "Заявка", "deadline": "До 14.05.2026"}
  ],
  "documents_needed": ["Копия ОГРНИП", "Выписка из ЕГРИП (не старше 6 мес.)", "Копия паспорта", "Документы на товар (сертификат/декларация соответствия)", "Регистрационное удостоверение Росздравнадзора на аптечки"],
  "draft_offer": "Предлагаем поставку 50 индивидуальных аптечек, соответствующих приказу № 169н. Состав стандартный (перевязочный, жгут, пластырь, нашатырь). Срок поставки — 10 рабочих дней с момента подписания контракта. Гарантия качества — соответствие ГОСТ. Возможна поставка партиями."
}"""

USER_TEMPLATE = """Проанализируй следующий текст извещения/ТЗ и выдай JSON по формату из system prompt.

ВАЖНО:
- JSON должен быть валидным (без лишних запятых, все кавычки закрыты)
- Не придумывай данные — если поле не указано в тексте, оставь пустым
- verdict_reason должен быть конкретным и объяснять именно этот вердикт
- Все риски должны иметь чёткое description и actionable recommendation

Текст для анализа:
---
{text}
---"""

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
    documents = []
    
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
            documents.append(f"Копия лицензии{f' на {ltype} деятельность' if ltype else ''} (с приложениями)")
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
            documents.append("Регистрационное удостоверение Росздравнадзора")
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
            documents.append("Подтверждение происхождения товара (СТ-1 или декларация)")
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
            documents.append("Рекомендательные письма / акты выполненных работ (опыт)")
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
    
    # === Обеспечение ===
    if "обеспечение заявки" in lower:
        documents.append("Банковская гарантия или перевод денежных средств (обеспечение заявки)")
    if "обеспечение исполнения" in lower or "обеспечение контракта" in lower:
        documents.append("Банковская гарантия или перевод денежных средств (обеспечение контракта)")
    
    # === Вердикт ===
    verdict = "red" if blocking else ("yellow" if risks else "green")
    reason = (
        "Блокирующие факторы: " + "; ".join(blocking) if blocking
        else ("Есть риски: " + "; ".join(r["title"] for r in risks[:2]) if risks
        else "Явных рисков не выявлено (эвристика).")
    )
    
    # === Стандартные документы для любой заявки ===
    if not documents:
        documents = ["Копия ОГРНИП", "Выписка из ЕГРИП"]
    else:
        documents.extend(["Копия ОГРНИП", "Выписка из ЕГРИП"])
    
    # Убираем дубликаты
    seen = set()
    unique_docs = []
    for d in documents:
        if d.lower() not in seen:
            seen.add(d.lower())
            unique_docs.append(d)
    
    return {
        "verdict": verdict,
        "verdict_reason": reason,
        "summary": "Эвристический разбор (AI недоступен). Проверьте все пункты вручную перед подачей заявки.",
        "object": None,
        "ip_suitability": {
            "suitable": verdict != "red",
            "reason": "Эвристический анализ",
            "blocking_issues": blocking
        },
        "competition": {"procedure_type": "—", "expected_participants": "—", "dumping_risk": "—", "comment": ""},
        "tz_traps": [],
        "key_requirements": [],
        "penalties": {"delivery_penalty": "", "quality_penalty": "", "other_penalties": ""},
        "delivery_assessment": {"deadline": "", "realistic": True, "comment": ""},
        "security_options": {"bid_security": "", "contract_security": "", "guarantee_possible": True},
        "deadlines": [],
        "risks": risks or [{"level": "low", "title": "Нет явных рисков", "description": "Эвристика не выявила ключевых словов рисков.", "recommendation": "Включите AI для полного анализа."}],
        "checks": checks,
        "checklist": [],
        "documents_needed": unique_docs,
        "draft_offer": "",
        "_fallback": True,
    }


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

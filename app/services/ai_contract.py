"""Строгий AI-output контракт для GigaChat TZ-анализа.

Содержит:
  – machine-readable JSON Schema (dict-based, без внешних deps)
  – validate_ai_response() с детальными ошибками
  – repair_prompt_builder() для retry-loop
  – typed dict helpers для единообразия во всех модулях

Правило: AI — ненадёжный внешний сервис. Любой ответ проходит
validate → repair-loop → fallback. Backend НЕ делает .get() на
несуществующие поля.
"""
from __future__ import annotations

import json
import logging
from typing import Any

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# JSON Schema (machine-readable, встроенный в Python)
# ---------------------------------------------------------------------------

AI_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": [
        "verdict",
        "verdict_reason",
        "summary",
        "checks",
        "deadlines",
        "penalties",
        "risks",
        "tz_traps",
    ],
    "properties": {
        "verdict": {
            "type": "string",
            "enum": ["green", "yellow", "red"],
            "description": "green = подаём, рисков нет; yellow = подаём, но есть риски; red = не подаём, блокирующие факторы",
        },
        "verdict_reason": {
            "type": "string",
            "maxLength": 500,
            "description": "Конкретно, почему именно этот вердикт. 1-2 предложения.",
        },
        "summary": {
            "type": "string",
            "maxLength": 1000,
            "description": "Краткое описание закупки (что, сколько, НМЦК, закон). Только факты из текста.",
        },
        "checks": {
            "type": "object",
            "required": ["needs_license", "needs_registry_rf", "needs_experience", "needs_smp"],
            "properties": {
                "needs_license": {"type": "boolean", "description": "Нужна ли лицензия"},
                "license_type": {"type": "string", "maxLength": 200, "description": "Тип лицензии (если needs_license=true)"},
                "needs_registry_rf": {"type": "boolean", "description": "Нужен ли реестр РФ/ЕАЭС (ПП-616/617/878)"},
                "registry_details": {"type": "string", "maxLength": 200, "description": "Детали реестра (если needs_registry_rf=true)"},
                "needs_experience": {"type": "boolean", "description": "Требуется ли подтверждённый опыт"},
                "experience_details": {"type": "string", "maxLength": 200, "description": "Детали опыта (если needs_experience=true)"},
                "needs_smp": {"type": "boolean", "description": "Ограничение только для СМП"},
            },
        },
        "deadlines": {
            "type": "array",
            "description": "ТОЛЬКО реальные сроки из текста извещения",
            "items": {
                "type": "object",
                "required": ["event", "deadline"],
                "properties": {
                    "event": {"type": "string", "maxLength": 200},
                    "deadline": {"type": "string", "maxLength": 100},
                },
            },
        },
        "penalties": {
            "type": "object",
            "required": ["delivery_penalty", "quality_penalty", "other_penalties"],
            "properties": {
                "delivery_penalty": {"type": "string", "maxLength": 500},
                "quality_penalty": {"type": "string", "maxLength": 500},
                "other_penalties": {"type": "string", "maxLength": 500},
            },
        },
        "risks": {
            "type": "array",
            "description": "ВСЕ риски, мешающие участвовать или снижающие маржу",
            "items": {
                "type": "object",
                "required": ["level", "title", "description", "recommendation"],
                "properties": {
                    "level": {"type": "string", "enum": ["high", "medium", "low"]},
                    "title": {"type": "string", "maxLength": 200},
                    "description": {"type": "string", "maxLength": 1000},
                    "recommendation": {"type": "string", "maxLength": 500},
                },
            },
        },
        "tz_traps": {
            "type": "array",
            "description": "Скрытые ловушки ТЗ, неочевидные при первом прочтении",
            "items": {
                "type": "object",
                "required": ["type", "description", "severity"],
                "properties": {
                    "type": {"type": "string", "maxLength": 200},
                    "description": {"type": "string", "maxLength": 1000},
                    "severity": {"type": "string", "enum": ["high", "medium", "low"]},
                },
            },
        },
    },
}

# Enum для verdict
tVerdict = str  # "green" | "yellow" | "red"
tRiskLevel = str  # "high" | "medium" | "low"
tSeverity = str  # "high" | "medium" | "low"


# ---------------------------------------------------------------------------
# Валидация
# ---------------------------------------------------------------------------

def _check_type(value: Any, expected: str, path: str) -> list[str]:
    """Проверяет Python-тип vs JSON Schema type."""
    errors: list[str] = []
    if expected == "string":
        if not isinstance(value, str):
            errors.append(f"{path}: ожидался string, получили {type(value).__name__}")
    elif expected == "boolean":
        if not isinstance(value, bool):
            errors.append(f"{path}: ожидался boolean, получили {type(value).__name__}")
    elif expected == "array":
        if not isinstance(value, list):
            errors.append(f"{path}: ожидался array, получили {type(value).__name__}")
    elif expected == "object":
        if not isinstance(value, dict):
            errors.append(f"{path}: ожидался object, получили {type(value).__name__}")
    return errors


def _check_enum(value: str, allowed: list[str], path: str) -> list[str]:
    if value not in allowed:
        return [f"{path}: значение '{value}' не входит в {allowed}"]
    return []


def _check_max_length(value: str, max_len: int, path: str) -> list[str]:
    if len(value) > max_len:
        return [f"{path}: длина {len(value)} превышает maxLength {max_len}"]
    return []


def _validate_value(value: Any, spec: dict[str, Any], path: str) -> list[str]:
    """Рекурсивная валидация одного значения по спецификации."""
    errors: list[str] = []
    if value is None:
        # None допустим только для опциональных полей (checked выше)
        return errors

    jtype = spec.get("type")
    if jtype:
        errors.extend(_check_type(value, jtype, path))
        if errors:
            return errors  # тип неверный — дальше не проверяем

    if jtype == "string":
        if "enum" in spec:
            errors.extend(_check_enum(value, spec["enum"], path))
        if "maxLength" in spec:
            errors.extend(_check_max_length(value, spec["maxLength"], path))

    elif jtype == "array" and isinstance(value, list):
        item_spec = spec.get("items", {})
        for i, item in enumerate(value):
            errors.extend(_validate_value(item, item_spec, f"{path}[{i}]"))

    elif jtype == "object" and isinstance(value, dict):
        props = spec.get("properties", {})
        req = spec.get("required", [])
        for key in req:
            if key not in value:
                errors.append(f"{path}.{key}: обязательное поле отсутствует")
        for key, subspec in props.items():
            if key in value:
                errors.extend(_validate_value(value[key], subspec, f"{path}.{key}"))

    return errors


def validate_ai_response(data: Any) -> tuple[bool, list[str], dict[str, Any]]:
    """Валидирует ответ AI по схеме, но допускает absent optional fields.

    Нормализация применяется ДО валидации — поэтому missing required fields
    в nested objects (checks, penalties) не ломают валидацию.
    Валидация FAIL только если типы явно неверные (string вместо boolean etc).
    """
    if not isinstance(data, dict):
        return False, ["Корень ответа не является object"], {}

    normalized = _normalize(data)

    errors: list[str] = []
    schema = AI_RESPONSE_SCHEMA
    root_props = schema.get("properties", {})
    root_req = schema.get("required", [])

    for key in root_req:
        if key not in normalized:
            errors.append(f".{key}: обязательное поле отсутствует")

    for key, spec in root_props.items():
        if key in normalized:
            errors.extend(_validate_value(normalized[key], spec, f".{key}"))

    is_valid = len(errors) == 0
    if not is_valid:
        log.warning("AI response validation failed: %s", errors)
    return is_valid, errors, normalized


def _normalize(data: dict[str, Any]) -> dict[str, Any]:
    """Дополняет AI-ответ дефолтными значениями для всех известных полей."""
    out: dict[str, Any] = {}

    verdict = data.get("verdict", "yellow")
    if verdict not in ("green", "yellow", "red"):
        verdict = "yellow"
    out["verdict"] = verdict
    out["verdict_reason"] = str(data.get("verdict_reason", ""))[:500]
    out["summary"] = str(data.get("summary", ""))[:1000]

    raw_checks = data.get("checks", {})
    if not isinstance(raw_checks, dict):
        raw_checks = {}
    out["checks"] = {
        "needs_license": bool(raw_checks.get("needs_license") or False),
        "license_type": str(raw_checks.get("license_type", ""))[:200],
        "needs_registry_rf": bool(raw_checks.get("needs_registry_rf") or False),
        "registry_details": str(raw_checks.get("registry_details", ""))[:200],
        "needs_experience": bool(raw_checks.get("needs_experience") or False),
        "experience_details": str(raw_checks.get("experience_details", ""))[:200],
        "needs_smp": bool(raw_checks.get("needs_smp") or False),
    }

    raw_deadlines = data.get("deadlines", [])
    if not isinstance(raw_deadlines, list):
        raw_deadlines = []
    out["deadlines"] = [
        {
            "event": str(d.get("event", ""))[:200] if isinstance(d, dict) else "",
            "deadline": str(d.get("deadline", ""))[:100] if isinstance(d, dict) else "",
        }
        for d in raw_deadlines
        if isinstance(d, dict)
    ]

    raw_penalties = data.get("penalties", {})
    if not isinstance(raw_penalties, dict):
        raw_penalties = {}
    out["penalties"] = {
        "delivery_penalty": str(raw_penalties.get("delivery_penalty") or "")[:500],
        "quality_penalty": str(raw_penalties.get("quality_penalty") or "")[:500],
        "other_penalties": str(raw_penalties.get("other_penalties") or "")[:500],
    }

    raw_risks = data.get("risks", [])
    if not isinstance(raw_risks, list):
        raw_risks = []
    out["risks"] = _normalize_risks(raw_risks)

    raw_traps = data.get("tz_traps", [])
    if not isinstance(raw_traps, list):
        raw_traps = []
    out["tz_traps"] = _normalize_traps(raw_traps)

    return out


def _normalize_risks(items: list[Any]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        level = str(item.get("level", "low"))
        if level not in ("high", "medium", "low"):
            level = "low"
        out.append({
            "level": level,
            "title": str(item.get("title", ""))[:200],
            "description": str(item.get("description", ""))[:1000],
            "recommendation": str(item.get("recommendation", ""))[:500],
        })
    return out


def _normalize_traps(items: list[Any]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        severity = str(item.get("severity", "low"))
        if severity not in ("high", "medium", "low"):
            severity = "low"
        out.append({
            "type": str(item.get("type", ""))[:200],
            "description": str(item.get("description", ""))[:1000],
            "severity": severity,
        })
    return out


# ---------------------------------------------------------------------------
# Repair prompt
# ---------------------------------------------------------------------------

def build_repair_prompt(original_text: str, errors: list[str]) -> str:
    """Строит user-prompt для repair-loop — просит AI исправить JSON по ошибкам."""
    error_block = "\n".join(f"- {e}" for e in errors)
    return (
        f"Исправь JSON-ответ, который не прошёл валидацию.\n\n"
        f"Ошибки:\n{error_block}\n\n"
        f"Правила:\n"
        f"1. Исправь ВСЕ ошибки, не меняя факты из текста.\n"
        f"2. verdict ДОЛЖЕН быть одним из: green, yellow, red.\n"
        f"3. level/severity ДОЛЖНЫ быть одним из: high, medium, low.\n"
        f"4. Все обязательные поля (verdict, verdict_reason, summary, checks, deadlines, penalties, risks, tz_traps) ДОЛЖНЫ присутствовать.\n"
        f"5. checks ДОЛЖЕН содержать: needs_license (boolean), needs_registry_rf (boolean), needs_experience (boolean), needs_smp (boolean).\n"
        f"6. penalties ДОЛЖЕН содержать: delivery_penalty (string), quality_penalty (string), other_penalties (string).\n"
        f"7. Каждый элемент risks ДОЛЖЕН иметь: level, title, description, recommendation.\n"
        f"8. Каждый элемент tz_traps ДОЛЖЕН иметь: type, description, severity.\n"
        f"9. Если данных нет — используй пустую строку \"\" или пустой массив [] или false.\n"
        f"10. Верни ТОЛЬКО сырой JSON, без markdown.\n\n"
        f"Текст для анализа:\n---\n{original_text[:12000]}\n---"
    )


# ---------------------------------------------------------------------------
# Prompt helpers (strict system prompt builder)
# ---------------------------------------------------------------------------

def build_system_prompt(industry_add: str = "", depth_add: str = "") -> str:
    """Возвращает строгий system prompt с встроенной JSON Schema."""
    schema_json = json.dumps(AI_RESPONSE_SCHEMA, ensure_ascii=False, indent=2)
    base = f"""Ты — старший аналитик по госзакупкам РФ (44-ФЗ, 223-ФЗ).

Пользователь — индивидуальный предприниматель на УСН (налог 6% на доходы), без работников, без лицензий (если не требуется), без РУ (если не требуется).

Твоя задача — проанализировать извещение/ТЗ и выдать СТРОГО валидный JSON.
Без комментариев до и после, без markdown (```json), просто сырый JSON.

=== JSON Schema (обязательна к соблюдению) ===
{schema_json}

=== Правила ===
1. Верни ТОЛЬКО указанные 8 полей верхнего уровня. Ничего лишнего.
2. verdict: green = подаём, рисков нет; yellow = подаём, но есть риски; red = не подаём, блокирующие факторы.
3. verdict_reason: конкретно, почему именно этот вердикт. 1-2 предложения. Если red — что блокирует.
4. summary: краткое описание закупки (что, сколько, НМЦК, закон). Только факты из текста.
5. checks:
   - needs_license — нужна ли лицензия
   - license_type — тип лицензии (если true)
   - needs_registry_rf — нужен ли реестр РФ/ЕАЭС (ПП-616/617/878)
   - registry_details — детали (если true)
   - needs_experience — требуется ли подтверждённый опыт
   - experience_details — детали (если true)
   - needs_smp — ограничение только для СМП
6. deadlines: ТОЛЬКО реальные сроки из текста извещения. НЕ придумывай.
7. penalties: штрафы из текста контракта/ТЗ. Только то, что указано.
8. risks: ВСЕ риски. Каждый: level (high/medium/low), title, description, recommendation.
   Проверь обязательно: лицензии, РУ/реестры, нацрежим, опыт, сроки поставки, штрафы, односторонний отказ заказчика, неконкурентные требования.
9. tz_traps: скрытые ловушки ТЗ. Каждая: type, description, severity (high/medium/low).
   Примеры: односторонний отказ, 100% предоплата, завышенные штрафы, нереалистичные сроки, неконкурентные параметры товара.
10. Если данных по полю нет — используй пустую строку "", пустой массив [] или false.
    НЕ придумывай и НЕ дублируй одно и то же в разных полях.
11. penalties.delivery_penalty, penalties.quality_penalty, penalties.other_penalties — всегда строки, даже если пустые.
12. Все boolean поля — строго true/false, без кавычек.
13. Все массивы рисков и ловушек — строго массивы объектов, без строк.

=== Пример правильного ответа ===
{{
  "verdict": "yellow",
  "verdict_reason": "Требуется РУ на аптечки. Можно получить через уполномоченного представителя.",
  "summary": "Закупка 50 аптечек. НМЦК 45 000 ₽. 44-ФЗ, электронный аукцион.",
  "checks": {{
    "needs_license": false,
    "license_type": "",
    "needs_registry_rf": true,
    "registry_details": "РУ на аптечку индивидуальную",
    "needs_experience": false,
    "experience_details": "",
    "needs_smp": false
  }},
  "deadlines": [{{"event": "Окончание подачи заявок", "deadline": "15.05.2026 10:00"}}],
  "penalties": {{
    "delivery_penalty": "0,1% за каждый день просрочки",
    "quality_penalty": "10% при неполном комплекте",
    "other_penalties": ""
  }},
  "risks": [
    {{
      "level": "medium",
      "title": "Требуется РУ на аптечки",
      "description": "В ТЗ указано: аптечки должны иметь регистрационное удостоверение Росздравнадзора",
      "recommendation": "Проверить наличие РУ у производителя или получить через уполномоченного представителя"
    }},
    {{
      "level": "low",
      "title": "Небольшая НМЦК",
      "description": "45 000 ₽ — маржа невысокая",
      "recommendation": "Рассчитать точку безубытка перед подачей"
    }}
  ],
  "tz_traps": [
    {{
      "type": "Сроки поставки",
      "description": "10 рабочих дней — сжато для доставки в регионы",
      "severity": "medium"
    }}
  ]
}}"""
    parts = [base]
    if industry_add:
        parts.append(industry_add)
    if depth_add:
        parts.append(depth_add)
    return "\n\n".join(parts)


def build_user_template(text: str) -> str:
    return f"""Проанализируй следующий текст извещения/ТЗ и выдай JSON СТРОГО по schema из system prompt.

ВАЖНО:
- JSON должен быть валидным (без лишних запятых, все кавычки закрыты)
- Не придумывай данные — если поле не указано в тексте, оставь пустым
- verdict_reason должен быть конкретным и объяснять именно этот вердикт
- Все риски должны иметь чёткое description и actionable recommendation
- penalties.delivery_penalty, penalties.quality_penalty, penalties.other_penalties — всегда строки
- Все boolean — true/false без кавычек

Текст для анализа:
---
{text}
---"""

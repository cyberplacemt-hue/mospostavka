"""Chunking и parallel analysis для больших ТЗ."""
from __future__ import annotations

import asyncio
import re
from typing import Any

from app.services import ai_contract, gigachat_ai

MAX_CHUNK_CHARS = 12000  # запас под prompt overhead
OVERLAP_CHARS = 500


def chunk_text(text: str, max_chars: int = MAX_CHUNK_CHARS, overlap: int = OVERLAP_CHARS) -> list[str]:
    """Разбивает ТЗ на чанки, стараясь сохранить заголовки разделов целыми."""
    if len(text) <= max_chars:
        return [text]

    # Паттерны заголовков: 1.2.3, Раздел 1, Приложение А, и т.д.
    header_patterns = [
        r"(?:^|\n)\s*(?:Раздел|Разд\.?|Пункт|П\.?|Приложение|Прил\.?|Требование|Треб\.?)\s*[IVX\d]+[.\)]?",
        r"(?:^|\n)\s*\d+[.\d\s]+[)\]]?\s*[А-ЯA-Z]",
        r"(?:^|\n)\s*\d+\.\s+[А-ЯA-Z]",
    ]
    combined = re.compile("|".join(header_patterns))

    # Найти все заголовки
    matches = list(combined.finditer(text))
    if not matches:
        # Нет заголовков — просто по max_chars
        chunks = []
        start = 0
        while start < len(text):
            end = min(start + max_chars, len(text))
            # Ищем ближайший перенос строки для чистого разрыва
            if end < len(text):
                nl = text.rfind("\n", start, end)
                if nl > start + max_chars // 2:
                    end = nl + 1
            chunks.append(text[start:end])
            start = end - overlap if end < len(text) else end
        return chunks

    # Разбиваем по заголовкам
    sections = []
    for i, m in enumerate(matches):
        start = m.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        sections.append((start, end, text[start:end]))

    # Объединяем секции в чанки не более max_chars
    chunks = []
    current = ""
    for _, _, sec_text in sections:
        if len(current) + len(sec_text) > max_chars and current:
            chunks.append(current)
            current = sec_text[-overlap:] if len(sec_text) > overlap else ""
        current += sec_text
    if current:
        chunks.append(current)

    return chunks if chunks else [text]


async def analyze_large_tz(
    text: str,
    *,
    model: str = gigachat_ai.DEFAULT_MODEL,
    system_prompt: str | None = None,
    max_tokens: int = 8192,
) -> dict[str, Any]:
    """Анализ большого ТЗ: chunking → parallel partial → merge."""
    chunks = chunk_text(text)
    if len(chunks) == 1:
        return await gigachat_ai.analyze_tz(
            chunks[0], model=model, system_prompt=system_prompt, max_tokens=max_tokens
        )

    # Parallel analysis of chunks
    partial_results = await asyncio.gather(*[
        gigachat_ai.analyze_tz(chunk, model="GigaChat-Lite")  # быстрая модель для partial
        for chunk in chunks
    ], return_exceptions=True)

    # Собираем и нормализуем partial-результаты
    valid: list[dict[str, Any]] = []
    for r in partial_results:
        if isinstance(r, dict):
            # Нормализуем даже fallback — гарантируем единообразие полей
            _, _, normalized = ai_contract.validate_ai_response(r)
            valid.append(normalized)

    if not valid:
        return gigachat_ai.heuristic_fallback(text)

    # Merge: aggregate risks, dedup, final verdict by master model
    all_risks: list[dict[str, Any]] = []
    all_traps: list[dict[str, Any]] = []
    seen_risk_titles: set[str] = set()

    for p in valid:
        for r in p.get("risks", []):
            title = r.get("title", "")
            if title and title not in seen_risk_titles:
                seen_risk_titles.add(title)
                all_risks.append(r)
        for t in p.get("tz_traps", []):
            t_type = t.get("type", "")
            if t_type and t_type not in seen_risk_titles:
                seen_risk_titles.add(t_type)
                all_traps.append(t)

    # Определяем вердикт по majority vote
    verdicts = [p.get("verdict", "yellow") for p in valid]
    if "red" in verdicts:
        final_verdict = "red"
    elif verdicts.count("green") > len(verdicts) // 2:
        final_verdict = "green"
    else:
        final_verdict = "yellow"

    # Собираем merge prompt для master model (строгий контракт — 8 полей)
    merge_context = f"""Объедини результаты анализа {len(valid)} частей ТЗ в единый JSON.

Вердикты частей: {verdicts}
Агрегированные риски ({len(all_risks)}):
"""
    for i, r in enumerate(all_risks[:15], 1):  # топ-15 рисков
        merge_context += f"{i}. [{r.get('level', '')}] {r.get('title', '')}: {r.get('description', '')[:100]}\n"

    merge_context += f"\nФинальный вердикт должен быть: {final_verdict} (если majority red → red, иначе yellow/green).\n"
    merge_context += "Верни JSON СТРОГО по 8-полевой схеме: verdict, verdict_reason, summary, checks, deadlines, penalties, risks, tz_traps."

    # Отправляем master model на merge
    master_result = await gigachat_ai.analyze_tz(
        merge_context, model=model, system_prompt=system_prompt, max_tokens=max_tokens
    )

    # Если master model не сработал — собираем ручной merge
    if master_result.get("_fallback"):
        best = valid[0]
        raw_merge = {
            "verdict": final_verdict,
            "verdict_reason": f"Объединённый анализ {len(valid)} частей ТЗ. Вердикт по majority vote.",
            "summary": best.get("summary", ""),
            "deadlines": best.get("deadlines", []),
            "penalties": best.get("penalties", {}),
            "risks": all_risks,
            "tz_traps": all_traps,
            "checks": best.get("checks", {}),
            "_merged": True,
        }
        _, _, normalized_merge = ai_contract.validate_ai_response(raw_merge)
        normalized_merge["_merged"] = True
        return normalized_merge

    # Если master сработал — дополняем агрегированными данными и нормализуем
    master_result["risks"] = master_result.get("risks", []) or all_risks
    master_result["tz_traps"] = master_result.get("tz_traps", []) or all_traps
    master_result["_merged"] = True
    _, _, normalized_master = ai_contract.validate_ai_response(master_result)
    normalized_master["_merged"] = True
    return normalized_master

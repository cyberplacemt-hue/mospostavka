"""Chunking и parallel analysis для больших ТЗ."""
from __future__ import annotations

import asyncio
import re
from typing import Any

from app.services import groq_ai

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


async def analyze_large_tz(text: str, *, model: str = groq_ai.DEFAULT_MODEL) -> dict[str, Any]:
    """Анализ большого ТЗ: chunking → parallel partial → merge."""
    chunks = chunk_text(text)
    if len(chunks) == 1:
        return await groq_ai.analyze_tz(chunks[0], model=model)

    # Parallel analysis of chunks
    partial_results = await asyncio.gather(*[
        groq_ai.analyze_tz(chunk, model="GigaChat-Lite")  # быстрая модель для partial
        for chunk in chunks
    ], return_exceptions=True)

    # Собираем валидные результаты
    valid = []
    for r in partial_results:
        if isinstance(r, dict) and not r.get("_fallback"):
            valid.append(r)
        elif isinstance(r, dict):
            valid.append(r)  # fallback тоже полезен

    if not valid:
        return groq_ai.heuristic_fallback(text)

    # Merge: aggregate risks, dedup, final verdict by master model
    all_risks = []
    all_traps = []
    all_docs = []
    all_reqs = []
    seen_risk_titles = set()
    seen_doc_titles = set()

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
        for d in p.get("documents_needed", []):
            if d and d not in seen_doc_titles:
                seen_doc_titles.add(d)
                all_docs.append(d)
        for req in p.get("key_requirements", []):
            if req and req not in seen_risk_titles:
                all_reqs.append(req)

    # Определяем вердикт по majority vote
    verdicts = [p.get("verdict", "yellow") for p in valid]
    if "red" in verdicts:
        final_verdict = "red"
    elif verdicts.count("green") > len(verdicts) // 2:
        final_verdict = "green"
    else:
        final_verdict = "yellow"

    # Собираем merge prompt для master model
    merge_context = f"""Объедини результаты анализа {len(valid)} частей ТЗ в единый JSON.

Вердикты частей: {verdicts}
Агрегированные риски ({len(all_risks)}):
"""
    for i, r in enumerate(all_risks[:15], 1):  # топ-15 рисков
        merge_context += f"{i}. [{r.get('level', '')}] {r.get('title', '')}: {r.get('description', '')[:100]}\n"

    merge_context += f"\nДокументы ({len(all_docs)}): {', '.join(all_docs[:20])}\n"
    merge_context += f"\nТребования ({len(all_reqs)}): {', '.join(all_reqs[:15])}\n"
    merge_context += f"\nФинальный вердикт должен быть: {final_verdict} (если majority red → red, иначе yellow/green)."

    # Отправляем master model на merge
    master_result = await groq_ai.analyze_tz(merge_context, model=model)

    # Если master model не сработал — собираем ручной merge
    if master_result.get("_fallback"):
        # Собираем best из partial
        best = valid[0]
        return {
            "verdict": final_verdict,
            "verdict_reason": f"Объединённый анализ {len(valid)} частей ТЗ. Вердикт по majority vote.",
            "summary": best.get("summary", ""),
            "object": best.get("object", ""),
            "ip_suitability": best.get("ip_suitability", {}),
            "competition": best.get("competition", {}),
            "tz_traps": all_traps,
            "key_requirements": all_reqs,
            "penalties": best.get("penalties", {}),
            "delivery_assessment": best.get("delivery_assessment", {}),
            "security_options": best.get("security_options", {}),
            "deadlines": best.get("deadlines", []),
            "risks": all_risks,
            "checks": best.get("checks", {}),
            "checklist": best.get("checklist", []),
            "documents_needed": all_docs,
            "draft_offer": best.get("draft_offer", ""),
            "_merged": True,
        }

    # Если master сработал — возвращаем его, но дополняем агрегированными данными
    master_result["risks"] = master_result.get("risks", []) or all_risks
    master_result["documents_needed"] = master_result.get("documents_needed", []) or all_docs
    master_result["tz_traps"] = master_result.get("tz_traps", []) or all_traps
    master_result["_merged"] = True
    return master_result

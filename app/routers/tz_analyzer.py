"""Модуль 1: AI-ассистент по техзаданиям с chunking и индустрийными пресетами."""
from __future__ import annotations

import logging
from pathlib import Path

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse

from app.template_engine import templates

from app.services import ai_contract, document_parser, gigachat_ai, tz_chunker

MAX_FILE_SIZE = 10 * 1024 * 1024

router = APIRouter()
log = logging.getLogger(__name__)


_INDUSTRY_PROMPTS = {
    "medical": "Ты — эксперт по медицинским поставкам. Особое внимание: лицензии, РУ Росздравнадзора, сертификаты, ГОСТ/приказы (169н, 915н), хранение, транспортировка, сроки годности.",
    "it": "Ты — эксперт по IT-закупкам. Особое внимание: лицензии на ПО, сертификаты ФСТЭК/ФСБ, совместимость, SLA, поддержка, обучение, сроки внедрения.",
    "construction": "Ты — эксперт по строительным закупкам. Особое внимание: СРО, лицензии на строительство, проектная документация, сметы, сроки, гарантии, технадзор.",
    "furniture": "Ты — эксперт по закупкам мебели и интерьера. Особое внимание: ГОСТы, материалы, сроки изготовления, доставка, сборка, гарантия.",
    "general": "Ты — эксперт по госзакупкам РФ (44-ФЗ, 223-ФЗ). Универсальный профиль.",
}

_DEPTH_MODES = {
    "quick": {"max_tokens": 2048, "model": "GigaChat-Lite", "prompt_add": "Краткий анализ: вердикт, риски (топ-3), документы (топ-5), checklist (топ-3)."},
    "standard": {"max_tokens": 4096, "model": "GigaChat", "prompt_add": "Стандартный полный анализ всех разделов."},
    "deep": {"max_tokens": 8192, "model": "GigaChat", "prompt_add": "Максимально детальный анализ: все риски, скрытые ловушки, экономика, конкуренты, стратегия аукциона."},
}


def _build_system_prompt(industry: str, depth: str) -> str:
    industry_add = _INDUSTRY_PROMPTS.get(industry, _INDUSTRY_PROMPTS["general"])
    depth_add = _DEPTH_MODES.get(depth, _DEPTH_MODES["standard"])["prompt_add"]
    return ai_contract.build_system_prompt(industry_add=industry_add, depth_add=depth_add)


@router.get("/", response_class=HTMLResponse)
async def page(request: Request):
    return templates.TemplateResponse("tz.html", {"request": request})


@router.post("/analyze", response_class=HTMLResponse)
async def analyze(
    request: Request,
    text: str = Form(""),
    file: UploadFile | None = File(None),
    industry: str = Form("general"),
    depth: str = Form("standard"),
):
    raw_text = (text or "").strip()

    error = None
    if file and file.filename:
        try:
            blob = await file.read()
            if len(blob) > MAX_FILE_SIZE:
                error = f"Файл слишком большой ({len(blob) // 1024 // 1024} МБ). Максимум {MAX_FILE_SIZE // 1024 // 1024} МБ."
            else:
                raw_text = document_parser.extract_text(file.filename, blob)
        except Exception as exc:
            log.warning("Не удалось прочитать файл %s: %s", file.filename, exc)
            error = "Не удалось прочитать файл. Попробуйте другой формат (PDF, DOCX, TXT)."

    if not raw_text and not error:
        error = "Загрузите файл (PDF/DOCX/TXT) или вставьте текст ТЗ."

    result = None
    if not error:
        # Быстрый анализ — универсальный профиль без привязки к отрасли
        effective_industry = "general" if depth == "quick" else industry
        depth_cfg = _DEPTH_MODES.get(depth, _DEPTH_MODES["standard"])
        system_prompt = _build_system_prompt(effective_industry, depth)
        try:
            # Для больших текстов используем chunking
            if len(raw_text) > tz_chunker.MAX_CHUNK_CHARS:
                result = await tz_chunker.analyze_large_tz(
                    raw_text,
                    system_prompt=system_prompt,
                    max_tokens=depth_cfg["max_tokens"],
                )
            else:
                result = await gigachat_ai.analyze_tz(
                    raw_text,
                    model=depth_cfg["model"],
                    system_prompt=system_prompt,
                    max_tokens=depth_cfg["max_tokens"],
                )
        except Exception as exc:
            log.warning("AI analyze error: %s", exc)
            error = "AI-анализ временно недоступен. Показан базовый разбор."
            result = gigachat_ai.heuristic_fallback(raw_text)

    return templates.TemplateResponse(
        "tz_result.html",
        {
            "request": request,
            "result": result,
            "error": error,
            "text_preview": raw_text[:1500],
            "industry": industry,
            "depth": depth,
        },
    )

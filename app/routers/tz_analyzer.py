"""Модуль 1: AI-ассистент по техзаданиям."""
from __future__ import annotations

import logging
from pathlib import Path

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from app.services import document_parser, groq_ai

MAX_FILE_SIZE = 10 * 1024 * 1024

router = APIRouter()
TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
log = logging.getLogger(__name__)


@router.get("/", response_class=HTMLResponse)
async def page(request: Request):
    return templates.TemplateResponse("tz.html", {"request": request})


@router.post("/analyze", response_class=HTMLResponse)
async def analyze(
    request: Request,
    text: str = Form(""),
    file: UploadFile | None = File(None),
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
            error = f"Не удалось прочитать файл: {exc}"

    if not raw_text and not error:
        error = "Загрузите файл (PDF/DOCX/TXT) или вставьте текст ТЗ."

    result = None
    if not error:
        try:
            result = await groq_ai.analyze_tz(raw_text)
        except groq_ai.GroqError as exc:
            error = f"AI-сервис недоступен: {exc}"
        except groq_ai.AIError as exc:
            result = groq_ai.heuristic_fallback(raw_text)

    return templates.TemplateResponse(
        "tz_result.html",
        {"request": request, "result": result, "error": error, "text_preview": raw_text[:1500]},
    )

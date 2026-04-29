"""Модуль 2: Анализ заказчика и конкурентов по ИНН."""
from __future__ import annotations

import re
from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from app.services import clearspending

router = APIRouter()
TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

_VALID_ROLES = {"supplier", "customer"}


def _is_inn(value: str) -> bool:
    return bool(re.fullmatch(r"\d{10}|\d{12}", (value or "").strip()))


@router.get("/", response_class=HTMLResponse)
async def page(request: Request, inn: str = "", role: str = "supplier"):
    return templates.TemplateResponse(
        "contractor.html",
        {"request": request, "prefill_inn": inn.strip(), "prefill_role": role},
    )


@router.post("/analyze", response_class=HTMLResponse)
async def analyze(
    request: Request,
    inn: str = Form(...),
    role: str = Form("supplier"),
):
    inn = inn.strip()
    error = None
    summary = None

    if role not in _VALID_ROLES:
        role = "supplier"

    if not _is_inn(inn):
        error = "ИНН должен содержать 10 цифр (юрлицо) или 12 (ИП/физлицо)."
    else:
        try:
            raw = await clearspending.contracts_by_inn(inn, role=role, limit=50)
            summary = clearspending.aggregate_contracts(raw)
        except clearspending.ClearSpendingError as exc:
            error = (
                f"Не удалось получить данные: {exc}. "
                "Источник — публичный реестр контрактов на zakupki.gov.ru. "
                "Если ошибка повторяется, попробуйте позже или проверьте ИНН."
            )
        except Exception as exc:
            error = f"Неожиданная ошибка: {exc}"

    return templates.TemplateResponse(
        "contractor_result.html",
        {
            "request": request,
            "inn": inn,
            "role": role,
            "summary": summary,
            "error": error,
        },
    )

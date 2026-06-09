"""Модуль 2: Анализ заказчика и конкурентов по ИНН."""
from __future__ import annotations

import logging
import re

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse

from app.template_engine import templates

from app.services import clearspending, inn_validator

router = APIRouter()
log = logging.getLogger(__name__)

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

    inn_valid, inn_msg = inn_validator.validate_inn(inn)

    if not _is_inn(inn):
        error = "ИНН должен содержать 10 цифр (юрлицо) или 12 (ИП/физлицо)."
    else:
        try:
            raw = await clearspending.contracts_by_inn(inn, role=role, limit=50)
            summary = clearspending.aggregate_contracts(raw)
        except clearspending.ClearSpendingError as exc:
            error = "Не удалось получить данные из реестра. Попробуйте позже или проверьте ИНН."
            log.warning("ClearSpending error for INN %s: %s", inn, exc)
        except Exception as exc:
            error = "Произошла непредвиденная ошибка. Попробуйте позже."
            log.warning("Contractor lookup error for INN %s: %s", inn, exc)

    return templates.TemplateResponse(
        "contractor_result.html",
        {
            "request": request,
            "inn": inn,
            "role": role,
            "summary": summary,
            "error": error,
            "inn_valid": inn_valid,
            "inn_msg": inn_msg,
        },
    )

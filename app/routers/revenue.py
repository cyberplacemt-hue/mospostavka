"""Трекер доходов ИП — контроль лимита АУСН 60 млн ₽/год."""
from __future__ import annotations

import asyncio
import datetime
import logging
from pathlib import Path

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse

from app.template_engine import templates

from app.services import db

AUSN_LIMIT = 60_000_000

router = APIRouter()
log = logging.getLogger(__name__)


def _current_year() -> int:
    return datetime.datetime.now().year


def _years() -> list[int]:
    y = _current_year()
    return list(range(y - 2, y + 2))


@router.get("/", response_class=HTMLResponse)
async def page(request: Request, year: int | None = None):
    target = year or _current_year()
    data = await asyncio.to_thread(db.get_revenue_year, target)
    return templates.TemplateResponse(
        "revenue.html",
        {
            "request": request,
            "year": target,
            "years": _years(),
            "total": data["total"],
            "limit": data["limit"],
            "pct": min(100, int(data["total"] / data["limit"] * 100)),
            "entries": data["entries"],
        },
    )


@router.post("/add", response_class=HTMLResponse)
async def add(
    request: Request,
    amount: str = Form(...),
    source: str = Form(""),
    reg_number: str = Form(""),
    year: int = Form(0),
):
    y = year or _current_year()
    try:
        a = float(amount.replace(" ", "").replace(",", "."))
    except ValueError:
        raise HTTPException(400, "Некорректная сумма")
    await asyncio.to_thread(db.add_revenue, y, a, source.strip(), reg_number.strip().replace(" ", ""))
    return await page(request, y)


@router.post("/delete", response_class=HTMLResponse)
async def delete_entry(request: Request, entry_id: int = Form(...), year: int = Form(0)):
    await asyncio.to_thread(db.delete_revenue, entry_id)
    return await page(request, year or _current_year())

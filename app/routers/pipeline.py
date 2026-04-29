"""Pipeline: управление списком извещений и их статусами."""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from app.services import db, groq_ai, notice_fetcher, ausn
from decimal import Decimal

router = APIRouter()
TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
log = logging.getLogger(__name__)

_ALLOWED_KEYS = {
    "reg_number", "title", "customer_name", "customer_inn",
    "nmck", "law", "status", "year",
}


@router.get("/", response_class=HTMLResponse)
async def page(request: Request):
    await asyncio.to_thread(db.init_db)
    notices = await asyncio.to_thread(db.list_notices, limit=50)
    counts = {
        s: await asyncio.to_thread(db.count_notices, status=s)
        for s in db.STATUS_ORDER
    }
    return templates.TemplateResponse(
        "pipeline.html",
        {"request": request, "notices": notices, "counts": counts, "statuses": db.STATUS_ORDER},
    )


@router.post("/add", response_class=HTMLResponse)
async def add_notice(
    request: Request,
    reg_number: str = Form(...),
):
    reg_number = reg_number.strip().replace(" ", "")
    if not reg_number.isdigit():
        raise HTTPException(400, "Номер извещения должен содержать только цифры")

    try:
        notice = await notice_fetcher.fetch_notice(reg_number)
    except notice_fetcher.NoticeFetchError as exc:
        raise HTTPException(404, str(exc))

    filtered = {k: v for k, v in notice.items() if k in _ALLOWED_KEYS}
    await asyncio.to_thread(db.upsert_notice, filtered)

    return await _render_dropdown(request)


@router.post("/delete", response_class=HTMLResponse)
async def delete_notice(
    request: Request,
    reg_number: str = Form(...),
):
    await asyncio.to_thread(db.delete_notice, reg_number.strip())
    return await _render_dropdown(request)


@router.post("/update-status", response_class=HTMLResponse)
async def update_status(
    request: Request,
    reg_number: str = Form(...),
    status: str = Form(...),
):
    reg_number = reg_number.strip()
    if status not in db.STATUS_ORDER:
        raise HTTPException(400, f"Недопустимый статус: {status}")
    await asyncio.to_thread(db.update_status, reg_number, status)
    return await _render_dropdown(request)


@router.post("/ai-analyze", response_class=HTMLResponse)
async def ai_analyze(
    request: Request,
    reg_number: str = Form(...),
):
    reg_number = reg_number.strip()
    await asyncio.to_thread(db.update_status, reg_number, "analyzing")
    try:
        notice_row = await asyncio.to_thread(db.get_notice, reg_number)
        if not notice_row or notice_row == -1:
            raise HTTPException(404, "Извещение не найдено")
        payload = notice_row.get("payload") or "{}"
        try:
            notice_data = json.loads(payload) if isinstance(payload, str) else payload
        except json.JSONDecodeError:
            notice_data = {}
        text = groq_ai.heuristic_fallback(str(notice_data)).get("summary", str(notice_data))
        if notice_data:
            parts = []
            for k in ("title", "customer_name", "nmck", "law"):
                if notice_data.get(k):
                    parts.append(str(notice_data[k]))
            text = " ".join(parts) if parts else str(notice_data)
        ai_result = await groq_ai.analyze_tz(text)
        await asyncio.to_thread(db.update_status, reg_number, "ai_done", ai_result=ai_result)
    except Exception as exc:
        log.warning("ai_analyze error: %s", exc)
        await asyncio.to_thread(db.update_status, reg_number, "error")
    return await _render_dropdown(request)


@router.post("/calc", response_class=HTMLResponse)
async def calc_notice(
    request: Request,
    reg_number: str = Form(...),
    cost: str = Form("0"),
    logistics: str = Form("0"),
    other_expenses: str = Form("0"),
    regime: str = Form("ausn_income"),
    target_profit: str = Form("0"),
):
    reg_number = reg_number.strip()
    await asyncio.to_thread(db.update_status, reg_number, "calculating")
    try:
        notice_row = await asyncio.to_thread(db.get_notice, reg_number)
        if not notice_row or notice_row == -1:
            raise HTTPException(404, "Извещение не найдено")
        nmck = Decimal(str(notice_row.get("nmck", 0)))
        cost_d = Decimal(str(cost or "0").replace(",", "."))
        log_d = Decimal(str(logistics or "0").replace(",", "."))
        oth_d = Decimal(str(other_expenses or "0").replace(",", "."))
        target_d = Decimal(str(target_profit or "0").replace(",", "."))
        break_even = ausn.break_even_price(cost_d, log_d, oth_d, regime, target_d)
        strategy = ausn.auction_strategy(nmck, break_even)
        calc_result = {
            "break_even": str(break_even),
            "strategy": strategy[:20],
            "regime": regime,
            "nmck": str(nmck),
        }
        await asyncio.to_thread(db.update_status, reg_number, "done", calc_result=calc_result)
    except Exception as exc:
        log.warning("calc error: %s", exc)
        await asyncio.to_thread(db.update_status, reg_number, "error")
    return await _render_dropdown(request)


async def _render_dropdown(request: Request) -> HTMLResponse:
    notices = await asyncio.to_thread(db.list_notices, limit=50)
    counts = {
        s: await asyncio.to_thread(db.count_notices, status=s)
        for s in db.STATUS_ORDER
    }
    return templates.TemplateResponse(
        "pipeline_dropdown.html",
        {"request": request, "notices": notices, "counts": counts, "statuses": db.STATUS_ORDER},
    )

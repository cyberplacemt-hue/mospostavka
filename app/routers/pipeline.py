"""Мои тендеры: управление списком извещений и их статусами."""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from app.services import db, groq_ai, notice_fetcher, ausn
from decimal import Decimal

router = APIRouter()
TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
log = logging.getLogger(__name__)


def _format_ai_result(data: dict) -> str:
    if not isinstance(data, dict):
        return str(data)
    lines = []
    verdict = data.get("verdict", "")
    reason = data.get("verdict_reason", "")
    if verdict:
        label = {"green": "Подаю", "yellow": "Внимание", "red": "Отказ"}.get(verdict, verdict)
        lines.append(f"Вердикт: {label}")
    if reason:
        lines.append(f"Причина: {reason}")
    if data.get("summary"):
        lines.append(f"Кратко: {data['summary']}")
    if data.get("object"):
        lines.append(f"Объект: {data['object']}")
    ip = data.get("ip_suitability")
    if isinstance(ip, dict) and ip.get("reason"):
        lines.append(f"ИП: {ip['reason']}")
    for r in data.get("risks", []):
        level = r.get("level", "")
        title = r.get("title", "")
        lines.append(f"Риск [{level}]: {title}")
    for req in data.get("key_requirements", []):
        lines.append(f"Требование: {req}")
    for doc in data.get("documents_needed", []):
        lines.append(f"Документ: {doc}")
    if data.get("draft_offer"):
        lines.append(f"Предложение: {data['draft_offer']}")
    if not lines:
        return str(data)
    return "\n".join(lines)


def _risk_score(data: dict) -> int:
    if not isinstance(data, dict):
        return 0
    score = 0
    verdict = data.get("verdict", "")
    if verdict == "red":
        score += 50
    elif verdict == "yellow":
        score += 20
    risks = data.get("risks", [])
    for r in risks:
        level = r.get("level", "")
        if level == "high":
            score += 15
        elif level == "medium":
            score += 8
        elif level == "low":
            score += 3
    checks = data.get("checks", {})
    if checks.get("needs_license"):
        score += 10
    if checks.get("needs_registry_rf"):
        score += 8
    if checks.get("needs_experience"):
        score += 5
    if checks.get("needs_smp"):
        score += 5
    ip = data.get("ip_suitability", {})
    if not ip.get("suitable", True):
        score += 30
    return min(score, 100)


_TRANSITIONS: dict[str, list[str]] = {
    "Найдена": ["Анализ", "Отказ"],
    "Анализ": ["Решение: подаю", "Отказ"],
    "Решение: подаю": ["Заявка готовится", "Отказ"],
    "Заявка готовится": ["Заявка подана", "Отказ"],
    "Заявка подана": ["Ожидание итогов", "Отказ"],
    "Ожидание итогов": ["Выиграл", "Проиграл"],
    "Выиграл": ["Исполнение"],
    "Исполнение": ["Завершено"],
    "Проиграл": ["Найдена"],
    "Завершено": [],
    "Отказ": ["Найдена"],
}

_ALLOWED_KEYS = {
    "reg_number", "title", "customer_name", "customer_inn",
    "nmck", "law", "status", "year",
}

_STATUS_LABELS = {
    "Найдена": "Найдена",
    "Анализ": "Анализ",
    "Решение: подаю": "Решение: подаю",
    "Заявка готовится": "Заявка готовится",
    "Заявка подана": "Заявка подана",
    "Ожидание итогов": "Ожидание итогов",
    "Выиграл": "Выиграл",
    "Проиграл": "Проиграл",
    "Исполнение": "Исполнение",
    "Завершено": "Завершено",
    "Отказ": "Отказ",
}

_STATUS_COLORS = {
    "Найдена": "badge-low",
    "Анализ": "badge-medium",
    "Решение: подаю": "badge-low",
    "Заявка готовится": "badge-medium",
    "Заявка подана": "badge-medium",
    "Ожидание итогов": "badge-medium",
    "Выиграл": "badge-low",
    "Проиграл": "badge-high",
    "Исполнение": "badge-medium",
    "Завершено": "badge-low",
    "Отказ": "badge-high",
}


@router.get("/", response_class=HTMLResponse)
async def page(request: Request):
    tenders = await asyncio.to_thread(db.list_tenders)
    counts = await asyncio.to_thread(db.count_by_status)
    return templates.TemplateResponse(
        "pipeline.html",
        {
            "request": request,
            "tenders": tenders,
            "counts": counts,
            "statuses": db.STATUS_ORDER,
            "status_labels": _STATUS_LABELS,
            "status_colors": _STATUS_COLORS,
            "transitions": _TRANSITIONS,
        },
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
    await asyncio.to_thread(db.save_tender, filtered)

    return await _render_dropdown(request)


@router.post("/delete", response_class=HTMLResponse)
async def delete_notice(
    request: Request,
    reg_number: str = Form(...),
):
    await asyncio.to_thread(db.delete_tender_by_reg, reg_number.strip())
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
    tender = await asyncio.to_thread(db.get_tender_by_reg, reg_number)
    if not tender:
        raise HTTPException(404, "Извещение не найдено")
    current = tender.get("status", "Найдена")
    allowed = _TRANSITIONS.get(current, db.STATUS_ORDER)
    if status not in allowed:
        raise HTTPException(400, f"Нельзя перейти из '{current}' в '{status}'. Доступные: {', '.join(allowed)}")
    await asyncio.to_thread(db.update_tender_status, tender["id"], status)
    return await _render_dropdown(request)


@router.post("/ai-analyze", response_class=HTMLResponse)
async def ai_analyze(
    request: Request,
    reg_number: str = Form(...),
):
    reg_number = reg_number.strip()
    tender = await asyncio.to_thread(db.get_tender_by_reg, reg_number)
    if not tender:
        raise HTTPException(404, "Извещение не найдено")
    await asyncio.to_thread(db.update_tender_status, tender["id"], "Анализ")
    try:
        text = str(tender.get("title", ""))
        if tender.get("customer_name"):
            text += f"\nЗаказчик: {tender['customer_name']}"
        if tender.get("nmck"):
            text += f"\nНМЦК: {tender['nmck']}"
        if tender.get("notes"):
            text += f"\n{tender['notes']}"
        ai_result = await groq_ai.analyze_tz(text)
        notes_text = _format_ai_result(ai_result)
        risk = _risk_score(ai_result)
        ai_json = json.dumps(ai_result, ensure_ascii=False, default=str) if isinstance(ai_result, dict) else ""
        next_action = _next_action_from_ai(ai_result, tender)
        await asyncio.to_thread(
            db.update_tender_economics,
            tender["id"],
            notes=notes_text,
            ai_analysis=ai_json,
            risk_score=risk,
            next_action=next_action,
        )
        await asyncio.to_thread(db.update_tender_status, tender["id"], "Решение: подаю")
    except Exception as exc:
        log.warning("ai_analyze error: %s", exc)
        await asyncio.to_thread(db.update_tender_status, tender["id"], "Отказ")
    return await _render_dropdown(request)


def _next_action_from_ai(ai_result: dict, tender: dict) -> str:
    if not isinstance(ai_result, dict):
        return "Проверьте AI-разбор"
    verdict = ai_result.get("verdict", "")
    if verdict == "red":
        return "Отказ: блокирующие факторы"
    risks = ai_result.get("risks", [])
    high_risks = [r for r in risks if r.get("level") == "high"]
    if high_risks:
        return f"Устранить риски: {high_risks[0].get('title', '')[:40]}"
    checklist = ai_result.get("checklist", [])
    if checklist:
        return f"Шаг {checklist[0].get('step', 1)}: {checklist[0].get('action', '')[:35]}"
    return "Подготовить заявку"


@router.post("/calc", response_class=HTMLResponse)
async def calc_notice(
    request: Request,
    reg_number: str = Form(...),
    cost: str = Form("0"),
    logistics: str = Form("0"),
    other_expenses: str = Form("0"),
    regime: str = Form("income"),
    target_profit: str = Form("0"),
):
    reg_number = reg_number.strip()
    tender = await asyncio.to_thread(db.get_tender_by_reg, reg_number)
    if not tender:
        raise HTTPException(404, "Извещение не найдено")
    try:
        nmck = Decimal(str(tender.get("nmck", 0)))
        cost_d = Decimal(str(cost or "0").replace(",", "."))
        log_d = Decimal(str(logistics or "0").replace(",", "."))
        oth_d = Decimal(str(other_expenses or "0").replace(",", "."))
        target_d = Decimal(str(target_profit or "0").replace(",", "."))
        break_even = ausn.break_even_price(cost_d, log_d, oth_d, regime, target_d)
        strategy = ausn.auction_strategy(nmck, break_even)
        await asyncio.to_thread(
            db.update_tender_economics,
            tender["id"],
            bid_price=float(nmck),
            cost=float(cost_d),
            logistics=float(log_d),
            other_expenses=float(oth_d),
            regime=regime,
            notes=strategy,
        )
        await asyncio.to_thread(db.update_tender_status, tender["id"], "Заявка готовится")
    except Exception as exc:
        log.warning("calc error: %s", exc)
        await asyncio.to_thread(db.update_tender_status, tender["id"], "Отказ")
    return await _render_dropdown(request)


async def _render_dropdown(request: Request) -> HTMLResponse:
    tenders = await asyncio.to_thread(db.list_tenders)
    counts = await asyncio.to_thread(db.count_by_status)
    return templates.TemplateResponse(
        "pipeline_dropdown.html",
        {
            "request": request,
            "tenders": tenders,
            "counts": counts,
            "statuses": db.STATUS_ORDER,
            "status_labels": _STATUS_LABELS,
            "status_colors": _STATUS_COLORS,
            "transitions": _TRANSITIONS,
        },
    )

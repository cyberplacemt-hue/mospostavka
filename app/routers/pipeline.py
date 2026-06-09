"""Мои тендеры: управление списком извещений и их статусами."""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse

from app.template_engine import templates

from app.services import db, gigachat_ai, notice_fetcher, ausn, report_generator
from decimal import Decimal

router = APIRouter()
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
    for r in data.get("risks", []):
        level = r.get("level", "")
        title = r.get("title", "")
        lines.append(f"Риск [{level}]: {title}")
    if not lines:
        return str(data)
    return "\n".join(lines)


def _urgent_count(tenders: list[dict]) -> int:
    now = datetime.now()
    count = 0
    for t in tenders:
        dl = t.get("deadline", "")
        if not dl:
            continue
        try:
            d = datetime.strptime(dl.strip()[:10], "%d.%m.%Y")
            if 0 <= (d - now).days <= 2:
                count += 1
        except ValueError:
            continue
    return count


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
    return min(score, 100)


# Unified lifecycle transitions (строгий, но не слишком)
_TRANSITIONS: dict[str, list[str]] = {
    "Найдена":    ["Анализ", "Решение: подаю", "Заявка готовится", "Отказ"],
    "Анализ":     ["Решение: подаю", "Отказ"],
    "Решение: подаю": ["Заявка готовится", "Отказ"],
    "Заявка готовится": ["Заявка подана", "Отказ"],
    "Заявка подана":    ["Ожидание итогов", "Отказ"],
    "Ожидание итогов":  ["Выиграл", "Проиграл", "Отказ"],
    "Выиграл":    ["Исполнение", "Завершено", "Отказ"],
    "Исполнение": ["Завершено", "Отказ"],
    "Завершено":  ["Найдена"],  # реактивация
    "Проиграл":   ["Найдена"],  # реактивация
    "Отказ":      ["Найдена", "Анализ", "Решение: подаю"],  # можно вернуть
}

_ALLOWED_KEYS = {
    "reg_number", "title", "customer_name", "customer_inn",
    "nmck", "law", "status", "year",
    "deadline_date", "okpd2", "attachments", "source", "raw_url",
    "customer_kpp", "customer_reg_number", "currency",
    "publish_date", "etp_name", "bid_security_raw", "contract_security_raw",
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
    urgent = _urgent_count(tenders)
    return templates.TemplateResponse(
        "pipeline.html",
        {
            "request": request,
            "tenders": tenders,
            "counts": counts,
            "urgent_count": urgent,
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

    existing = await asyncio.to_thread(db.get_tender_by_reg, reg_number)
    if existing:
        return await _render_dropdown(request, flash_msg=f"Извещение {reg_number} уже в списке.")

    try:
        notice = await notice_fetcher.fetch_notice(reg_number)
    except notice_fetcher.NoticeFetchError as exc:
        raise HTTPException(404, str(exc))

    filtered = {k: v for k, v in notice.items() if k in _ALLOWED_KEYS}
    await asyncio.to_thread(db.save_tender, filtered)

    return await _render_dropdown(request, flash_msg=f"Добавлено: {reg_number}")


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
    reason: str = Form(""),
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
    await asyncio.to_thread(db.update_tender_status, tender["id"], status, reason=reason or None)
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
        # Используем calc_strategy если есть, иначе notes
        prev_notes = tender.get("calc_strategy") or tender.get("notes") or ""
        if prev_notes:
            text += f"\n{prev_notes}"
        ai_result = await gigachat_ai.analyze_tz(text)
        notes_text = _format_ai_result(ai_result)
        risk = _risk_score(ai_result)
        ai_json = json.dumps(ai_result, ensure_ascii=False, default=str) if isinstance(ai_result, dict) else ""
        next_action = _next_action_from_ai(ai_result, tender)
        verdict = ai_result.get("verdict", "") if isinstance(ai_result, dict) else ""
        from datetime import datetime as _dt
        await asyncio.to_thread(
            db.update_tender_economics,
            tender["id"],
            notes=notes_text,
            ai_analysis=ai_json,
            risk_score=risk,
            next_action=next_action,
            ai_verdict=verdict,
            last_ai_at=_dt.now().isoformat(),
        )
        # Статус зависит от AI-вердикта
        if verdict == "red":
            reason = ai_result.get("verdict_reason", "AI: блокирующие факторы") if isinstance(ai_result, dict) else "AI: блокирующие факторы"
            await asyncio.to_thread(db.update_tender_status, tender["id"], "Отказ", reason=reason)
        else:
            await asyncio.to_thread(db.update_tender_status, tender["id"], "Решение: подаю")
    except Exception as exc:
        log.warning("ai_analyze error: %s", exc)
        await asyncio.to_thread(db.update_tender_status, tender["id"], "Отказ", reason="AI-анализ недоступен")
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
    traps = ai_result.get("tz_traps", [])
    if traps:
        return f"Проверить ловушку: {traps[0].get('type', '')[:35]}"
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
        # Economic score: 0-100 based on margin vs NMCK
        margin_pct = float((nmck - cost_d - log_d - oth_d) / nmck * 100) if nmck else 0
        economic_score = max(0, min(100, int(margin_pct * 2)))  # rough heuristic
        await asyncio.to_thread(
            db.update_tender_economics,
            tender["id"],
            bid_price=float(nmck),
            cost=float(cost_d),
            logistics=float(log_d),
            other_expenses=float(oth_d),
            regime=regime,
            calc_strategy=strategy,
            economic_score=economic_score,
        )
        # НЕ меняем статус автоматически — пользователь решает через dropdown
    except Exception as exc:
        log.warning("calc error: %s", exc)
    return await _render_dropdown(request)


async def _render_dropdown(request: Request, flash_msg: str = "") -> HTMLResponse:
    tenders = await asyncio.to_thread(db.list_tenders)
    counts = await asyncio.to_thread(db.count_by_status)
    urgent = _urgent_count(tenders)
    return templates.TemplateResponse(
        "pipeline_dropdown.html",
        {
            "request": request,
            "tenders": tenders,
            "counts": counts,
            "urgent_count": urgent,
            "statuses": db.STATUS_ORDER,
            "status_labels": _STATUS_LABELS,
            "status_colors": _STATUS_COLORS,
            "transitions": _TRANSITIONS,
            "flash_msg": flash_msg,
        },
    )


@router.post("/export-report", response_class=HTMLResponse)
async def export_report(request: Request, tender_id: int = Form(...)):
    tender = await asyncio.to_thread(db.get_tender, tender_id)
    if not tender:
        raise HTTPException(404, "Извещение не найдено")
    ai_data = {}
    try:
        raw = tender.get("ai_analysis", "") or ""
        if raw:
            ai_data = json.loads(raw)
    except Exception:
        pass
    try:
        path = report_generator.generate_report(dict(tender), ai_data)
        msg = f'Отчёт сохранён: <code class="font-mono text-xs">{path.name}</code> в папку «Отчет по тендерам» на рабочем столе'
    except Exception as exc:
        log.warning("Report export failed: %s", exc)
        msg = "Ошибка при сохранении отчёта"
    return f'<span class="text-xs px-2 py-1 rounded bg-emerald-100 text-emerald-700 font-medium">{msg}</span>'


@router.get("/kp/{tender_id}", response_class=HTMLResponse)
async def kp_preview(request: Request, tender_id: int):
    tender = await asyncio.to_thread(db.get_tender, tender_id)
    if not tender:
        raise HTTPException(404, "Извещение не найдено")
    from datetime import datetime
    return templates.TemplateResponse(
        "kp.html",
        {
            "request": request,
            "tender_id": tender_id,
            "reg_number": tender.get("reg_number", ""),
            "title": tender.get("title", ""),
            "customer_name": tender.get("customer_name", ""),
            "customer_inn": tender.get("customer_inn", ""),
            "bid_price": tender.get("bid_price") or tender.get("nmck") or 0,
            "nmck": tender.get("nmck") or 0,
            "logistics": tender.get("logistics") or 0,
            "deadline": tender.get("deadline", ""),
            "date_str": datetime.now().strftime("%d.%m.%Y"),
            "regime": tender.get("regime", "usn_income"),
        },
    )


@router.post("/export-excel", response_class=HTMLResponse)
async def export_excel(request: Request, tender_id: int = Form(...)):
    tender = await asyncio.to_thread(db.get_tender, tender_id)
    if not tender:
        raise HTTPException(404, "Извещение не найдено")
    try:
        path = report_generator.generate_excel(dict(tender))
        msg = f'Excel сохранён: <code class="font-mono text-xs">{path.name}</code> в папку «Отчет по тендерам»'
    except Exception as exc:
        log.warning("Excel export failed: %s", exc)
        msg = "Ошибка при сохранении Excel"
    return f'<span class="text-xs px-2 py-1 rounded bg-emerald-100 text-emerald-700 font-medium">{msg}</span>'


@router.post("/refresh", response_class=HTMLResponse)
async def refresh_notice(request: Request, reg_number: str = Form(...)):
    reg_number = reg_number.strip()
    tender = await asyncio.to_thread(db.get_tender_by_reg, reg_number)
    if not tender:
        raise HTTPException(404, "Извещение не найдено")
    try:
        notice = await notice_fetcher.fetch_notice(reg_number)
    except Exception as exc:
        log.warning("Refresh failed for %s: %s", reg_number, exc)
        return f'<span class="text-xs px-2 py-1 rounded bg-red-100 text-red-700 font-medium">Не удалось обновить данные</span>'
    refresh_data = {
        "reg_number": reg_number,
        "title": notice.get("title", ""),
        "customer_name": notice.get("customer_name", ""),
        "customer_inn": notice.get("customer_inn", ""),
        "nmck": notice.get("nmck", 0),
        "deadline_date": notice.get("deadline_date", ""),
        "law": notice.get("law", ""),
        "okpd2": notice.get("okpd2", []),
        "attachments": notice.get("attachments", []),
        "source": notice.get("source", ""),
        "raw_url": notice.get("raw_url", ""),
        "bid_price": tender.get("bid_price", 0),
        "cost": tender.get("cost", 0),
        "logistics": tender.get("logistics", 0),
        "other_expenses": tender.get("other_expenses", 0),
        "discount_pct": tender.get("discount_pct", 5),
        "regime": tender.get("regime", "usn_income"),
        "status": tender.get("status", "Найдена"),
    }
    await asyncio.to_thread(db.save_tender, refresh_data)
    return await _render_dropdown(request)


@router.get("/card/{tender_id}", response_class=HTMLResponse)
async def tender_card(request: Request, tender_id: int):
    tender = await asyncio.to_thread(db.get_tender, tender_id)
    if not tender:
        raise HTTPException(404, "Извещение не найдено")
    ai_data = {}
    try:
        raw = tender.get("ai_analysis", "") or ""
        if raw:
            ai_data = json.loads(raw)
    except Exception:
        pass
    note_lines = []
    if tender.get("notes"):
        note_lines = tender["notes"].split("\n")
    attachments = []
    try:
        att_raw = tender.get("attachments", "") or ""
        if att_raw:
            attachments = json.loads(att_raw)
    except Exception:
        pass
    _REGIME_LABELS = {
        "ausn_income": "АУСН «Доходы» 8%",
        "income": "АУСН «Доходы» 8%",
        "ausn_dr": "АУСН «Доходы−Расходы» 20%",
        "income_minus_expenses": "АУСН «Доходы−Расходы» 20%",
        "usn_income": "УСН «Доходы» 6%",
        "usn_dr": "УСН «Доходы−Расходы» 15%",
        "income_minus_expenses_usn": "УСН «Доходы−Расходы» 15%",
        "osno": "ОСНО",
        "psn": "ПСН (Патент)",
    }
    regime_key = tender.get("regime", "") or ""
    regime_label = _REGIME_LABELS.get(regime_key, regime_key)
    return templates.TemplateResponse(
        "tender_card.html",
        {
            "request": request,
            "tender": tender,
            "ai": ai_data,
            "attachments": attachments,
            "note_lines": note_lines,
            "status_label": _STATUS_LABELS.get(tender.get("status", ""), tender.get("status", "")),
            "status_colors": _STATUS_COLORS,
            "regime_label": regime_label,
        },
    )

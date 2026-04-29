"""Авто-разбор закупки по номеру извещения.

Объединяет 3 модуля: загрузка карточки → AI-разбор → калькулятор.
"""
from __future__ import annotations

import asyncio
import io
import logging
import re
import zipfile
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

import httpx
from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.templating import Jinja2Templates

from app.services import ausn, document_parser, groq_ai, notice_fetcher

router = APIRouter()
TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
log = logging.getLogger(__name__)

MAX_ZIP_BYTES = 200 * 1024 * 1024


def _d(value, default: Decimal = Decimal("0")) -> Decimal:
    if value is None:
        return default
    try:
        d = Decimal(str(value).replace(",", ".").replace(" ", ""))
        if d.is_nan() or d.is_infinite():
            return default
        return d
    except Exception:
        return default


def _m(value) -> Decimal:
    try:
        d = Decimal(str(value))
        if d.is_nan() or d.is_infinite():
            return Decimal("0")
        try:
            return d.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        except InvalidOperation:
            return Decimal(str(round(float(d), 2)))
    except Exception:
        return Decimal("0")

def _is_allowed_url(url: str) -> bool:
    from urllib.parse import urlparse
    try:
        parsed = urlparse(url)
        return parsed.scheme == "https" and parsed.hostname in (
            "zakupki.gov.ru", "lk.zakupki.gov.ru"
        )
    except Exception:
        return False


@router.get("/", response_class=HTMLResponse)
async def page(request: Request):
    return templates.TemplateResponse("auto.html", {"request": request})


@router.post("/lookup", response_class=HTMLResponse)
async def lookup(
    request: Request,
    reg_number: str = Form(...),
    cost: str = Form("0"),
    logistics: str = Form("0"),
    other_expenses: str = Form("0"),
    regime: str = Form("ausn_income"),
    target_profit: str = Form("0"),
    discount_pct: str = Form("5"),
    ai_analyze: str = Form(""),
    has_employees: str = Form(""),
    entity: str = Form("ip"),
):
    notice = None
    error = None
    ai_result = None
    economics = None
    break_even = None
    strategy = None
    ai_source = None
    calc_error = None

    has_emp = has_employees in ("on", "true", "1", "yes")
    if entity not in ("ip", "ooo"):
        entity = "ip"

    try:
        notice = await notice_fetcher.fetch_notice(reg_number)
    except notice_fetcher.NoticeFetchError as exc:
        error = str(exc)

    if notice and notice.get("nmck", 0) > 0:
        nmck = _d(notice["nmck"])
        disc = _d(discount_pct or "5", Decimal("5"))
        if disc < 0 or disc > 99:
            disc = Decimal("5")
        bid_price = _m(nmck * (Decimal("100") - disc) / Decimal("100"))

        cost_d = _d(cost)
        log_d = _d(logistics)
        oth_d = _d(other_expenses)
        target_d = _d(target_profit)

        bid_sec_pct = Decimal("1")
        contract_sec_pct = Decimal("5")
        if notice.get("bid_security_raw"):
            m = re.search(r"([\d,.\s]+)\s*%?", notice["bid_security_raw"])
            if m:
                parsed = _d(m.group(1).replace(" ", ""), None)
                if parsed is not None and 0 < parsed <= 100:
                    bid_sec_pct = parsed
        if notice.get("contract_security_raw"):
            m = re.search(r"([\d,.\s]+)\s*%?", notice["contract_security_raw"])
            if m:
                parsed = _d(m.group(1).replace(" ", ""), None)
                if parsed is not None and 0 < parsed <= 100:
                    contract_sec_pct = parsed

        economics = ausn.TenderEconomics(
            revenue=bid_price,
            cost=cost_d,
            logistics=log_d,
            other_expenses=oth_d,
            bid_security_pct=bid_sec_pct if bid_sec_pct is not None else Decimal("1"),
            contract_security_pct=contract_sec_pct if contract_sec_pct is not None else Decimal("5"),
            nmck=nmck,
            regime=regime,
        )
        try:
            break_even = ausn.break_even_price(cost_d, log_d, oth_d, regime, target_d)
            strategy = ausn.auction_strategy(nmck, break_even)
        except Exception as exc:
            log.warning("calc error: %s", exc)
            break_even = None
            calc_error = str(exc)

    if notice and ai_analyze == "on":
        text_for_ai = _collect_text(notice)
        if text_for_ai.strip():
            try:
                ai_result = await groq_ai.analyze_tz(text_for_ai)
                ai_source = "groq" if not ai_result.get("_fallback") else "fallback"
            except groq_ai.GroqError as exc:
                log.warning("GroqError: %s — используем эвристику", exc)
                ai_result = groq_ai.heuristic_fallback(text_for_ai)
                ai_source = "fallback"
            except groq_ai.AIError as exc:
                log.warning("AIError: %s — используем эвристику", exc)
                ai_result = groq_ai.heuristic_fallback(text_for_ai)
                ai_source = "fallback"

    return templates.TemplateResponse(
        "auto_result.html",
        {
            "request": request,
            "notice": notice,
            "error": error,
            "economics": economics,
            "break_even": break_even,
            "strategy": strategy,
            "regime": regime,
            "ai_result": ai_result,
            "ai_source": ai_source,
            "discount_pct": discount_pct,
            "calc_error": calc_error,
        },
    )


def _collect_text(notice: dict) -> str:
    parts = [
        f"Извещение № {notice.get('reg_number')}",
        f"Закон: {notice.get('law')}",
        f"Заказчик: {notice.get('customer_name')} (ИНН {notice.get('customer_inn')})",
        f"Объект закупки: {notice.get('title')}",
        f"НМЦК: {notice.get('nmck')} ₽",
        f"ОКПД2: {', '.join(notice.get('okpd2') or [])}",
        f"Электронная площадка: {notice.get('etp_name')}",
        f"Размещено: {notice.get('publish_date')}",
        f"Окончание подачи заявок: {notice.get('deadline_date')}",
    ]
    if notice.get("bid_security_raw"):
        parts.append(f"Обеспечение заявки: {notice['bid_security_raw']}")
    if notice.get("contract_security_raw"):
        parts.append(f"Обеспечение контракта: {notice['contract_security_raw']}")
    return "\n".join(parts)


_SAFE_NAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _safe_filename(name: str, default: str = "document") -> str:
    name = _SAFE_NAME_RE.sub("_", name).strip().strip(".")
    return (name or default)[:200]


@router.get("/download-all")
async def download_all(reg_number: str):
    reg_number = reg_number.strip().replace(" ", "")
    if not reg_number.isdigit():
        raise HTTPException(400, "Номер извещения должен содержать только цифры")

    try:
        notice = await notice_fetcher.fetch_notice(reg_number)
    except notice_fetcher.NoticeFetchError as exc:
        raise HTTPException(404, str(exc))

    attachments = notice.get("attachments") or []
    if not attachments:
        raise HTTPException(404, "Для этого извещения документы не найдены")

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
        )
    }

    used_names: set[str] = set()
    buf = io.BytesIO()
    total_bytes = 0

    async with httpx.AsyncClient(
        timeout=60, headers=headers, follow_redirects=True
    ) as client:
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            summary = [
                f"Извещение: {notice.get('reg_number', reg_number)}",
                f"Наименование: {notice.get('title', '')}",
                f"Заказчик: {notice.get('customer_name', '')}",
                f"ИНН заказчика: {notice.get('customer_inn', '')}",
                f"НМЦК: {notice.get('nmck_raw') or notice.get('nmck', '')}",
                f"Источник: {notice.get('raw_url', '')}",
                "",
                "Файлы:",
            ]

            ok_count = 0
            for idx, att in enumerate(attachments, 1):
                url = att.get("url")
                name = att.get("name") or f"document_{idx}"
                if not url:
                    continue
                if not _is_allowed_url(url):
                    summary.append(f"  [ПРОПУСК: внешний URL] {name}")
                    continue
                try:
                    resp = await client.get(url)
                    if resp.status_code != 200:
                        summary.append(f"  [ОШИБКА {resp.status_code}] {name}")
                        continue
                    total_bytes += len(resp.content)
                    if total_bytes > MAX_ZIP_BYTES:
                        summary.append(f"  [ПРЕВЫШЕН ЛИМИТ {MAX_ZIP_BYTES // 1024 // 1024} МБ] {name}")
                        break
                    cd = resp.headers.get("content-disposition", "")
                    cd_name = ""
                    m = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)\"?", cd)
                    if m:
                        from urllib.parse import unquote
                        cd_name = unquote(m.group(1))
                    final_name = _safe_filename(cd_name or name)
                    base = final_name
                    counter = 2
                    while final_name in used_names:
                        if "." in base:
                            stem, ext = base.rsplit(".", 1)
                            final_name = f"{stem}_{counter}.{ext}"
                        else:
                            final_name = f"{base}_{counter}"
                        counter += 1
                    used_names.add(final_name)
                    zf.writestr(final_name, resp.content)
                    ok_count += 1
                    summary.append(f"  [OK] {final_name} ({len(resp.content) // 1024} КБ)")
                except Exception as exc:
                    log.warning("download_all: не удалось скачать %s: %s", name, exc)
                    summary.append(f"  [ОШИБКА] {name}: {exc}")

            if ok_count == 0:
                raise HTTPException(502, "Не удалось скачать ни одного файла с zakupki.gov.ru")

            zf.writestr("_README.txt", "\n".join(summary))

    buf.seek(0)
    archive_name = f"извещение_{reg_number}.zip"
    from urllib.parse import quote
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={
            "Content-Disposition": (
                f"attachment; filename=archive.zip; filename*=UTF-8''{quote(archive_name)}"
            )
        },
    )


def _parse_deadline_hhmm(deadline_raw: str) -> str:
    m = re.search(r"(\d{2}:\d{2})", deadline_raw)
    if m:
        return m.group(1)
    return ""

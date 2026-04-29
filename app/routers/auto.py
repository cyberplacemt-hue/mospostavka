"""Авто-разбор закупки по номеру извещения.

Объединяет 3 модуля: загрузка карточки → AI-разбор → калькулятор.
"""
from __future__ import annotations

import asyncio
import io
import re
import zipfile
from decimal import Decimal

import httpx
from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.templating import Jinja2Templates

from app.services import ausn, document_parser, groq_ai, notice_fetcher

router = APIRouter()
templates = Jinja2Templates(directory="app/templates")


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
    regime: str = Form("income"),
    target_profit: str = Form("0"),
    discount_pct: str = Form("5"),
    ai_analyze: str = Form(""),
):
    notice = None
    error = None
    ai_result = None
    economics = None
    break_even = None
    strategy = None
    ai_source = None

    # 1. Получаем карточку закупки
    try:
        notice = await notice_fetcher.fetch_notice(reg_number)
    except notice_fetcher.NoticeFetchError as exc:
        error = str(exc)

    # 2. Калькулятор: подставляем НМЦК и снижение
    if notice and notice.get("nmck", 0) > 0:
        nmck = Decimal(str(notice["nmck"]))
        try:
            disc = Decimal(str(discount_pct or "5").replace(",", "."))
        except Exception:  # noqa: BLE001
            disc = Decimal("5")
        bid_price = (nmck * (Decimal("100") - disc) / Decimal("100")).quantize(Decimal("0.01"))

        try:
            cost_d = Decimal(str(cost or "0").replace(",", "."))
            log_d = Decimal(str(logistics or "0").replace(",", "."))
            oth_d = Decimal(str(other_expenses or "0").replace(",", "."))
            target_d = Decimal(str(target_profit or "0").replace(",", "."))
        except Exception:  # noqa: BLE001
            cost_d = log_d = oth_d = target_d = Decimal("0")

        economics = ausn.TenderEconomics(
            revenue=bid_price,
            cost=cost_d,
            logistics=log_d,
            other_expenses=oth_d,
            bid_security_pct=Decimal("1"),
            contract_security_pct=Decimal("5"),
            nmck=nmck,
            regime=regime,
        )
        break_even = ausn.break_even_price(cost_d, log_d, oth_d, regime, target_d)
        strategy = ausn.auction_strategy(nmck, break_even)

    # 3. AI-разбор: если попросили и есть текст
    if notice and ai_analyze == "on":
        text_for_ai = _collect_text(notice)
        # Пробуем дополнительно подкачать первое подходящее вложение
        if notice.get("attachments"):
            text_for_ai += "\n\n=== Документация ===\n" + await _download_first_doc(notice["attachments"])
        if text_for_ai.strip():
            try:
                ai_result = await groq_ai.analyze_tz(text_for_ai)
                ai_source = "groq" if not ai_result.get("_fallback") else "fallback"
            except groq_ai.GroqError as exc:
                error = (error + " | " if error else "") + f"AI: {exc}"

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
    """Скачивает все документы извещения одним архивом .zip."""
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

    async with httpx.AsyncClient(
        timeout=60, headers=headers, follow_redirects=True, verify=False
    ) as client:
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            # Пишем краткую сводку в реадми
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
                try:
                    resp = await client.get(url)
                    if resp.status_code != 200:
                        summary.append(f"  [ОШИБКА {resp.status_code}] {name}")
                        continue
                    # Имя файла — берём из Content-Disposition, если есть
                    cd = resp.headers.get("content-disposition", "")
                    cd_name = ""
                    m = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)\"?", cd)
                    if m:
                        from urllib.parse import unquote
                        cd_name = unquote(m.group(1))
                    final_name = _safe_filename(cd_name or name)
                    # Дедублируем имена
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
                except Exception as exc:  # noqa: BLE001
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


async def _download_first_doc(attachments: list[dict]) -> str:
    """Скачивает первое приложение PDF/DOCX и извлекает текст. Тихо игнорирует ошибки."""
    for att in attachments:
        url = att.get("url", "")
        name = att.get("name", "").lower()
        if not (name.endswith(".pdf") or name.endswith(".docx")):
            continue
        try:
            filename, blob = await asyncio.wait_for(
                notice_fetcher.fetch_attachment_text(url), timeout=25
            )
            return document_parser.extract_text(filename, blob)[:18000]
        except Exception:  # noqa: BLE001
            continue
    return ""

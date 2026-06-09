"""Поиск закупок по ключевым словам."""
from __future__ import annotations

import logging

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse

from app.template_engine import templates
from app.services import search as search_svc

router = APIRouter()
log = logging.getLogger(__name__)


@router.get("/", response_class=HTMLResponse)
async def page(request: Request):
    settings = search_svc.load_search_settings()
    return templates.TemplateResponse("search.html", {
        "request": request,
        "regions": search_svc.REGIONS,
        "period_options": search_svc.PERIOD_OPTIONS,
        "sort_options": search_svc.SORT_OPTIONS,
        "okpd2_groups": search_svc.OKPD2_GROUPS,
        "settings": settings,
    })


@router.post("/find", response_class=HTMLResponse)
async def find(
    request: Request,
    query: str = Form(...),
    price_from: str = Form(""),
    price_to: str = Form(""),
    region_code: str = Form(""),
    period_days: str = Form("14"),
    hide_stale: str = Form("on"),
    hide_expired: str = Form("on"),
    sort_by: str = Form("newest"),
    okpd2: str = Form(""),
    page: str = Form("1"),
):
    query = query.strip()
    pf = 0.0
    pt = 0.0
    try:
        pf = float(price_from.replace(",", ".")) if price_from.strip() else 0.0
    except ValueError:
        pass
    try:
        pt = float(price_to.replace(",", ".")) if price_to.strip() else 0.0
    except ValueError:
        pass
    pg = 1
    try:
        pg = int(page) if page else 1
    except ValueError:
        pass
    pd = 14
    try:
        pd = int(period_days) if period_days else 14
    except ValueError:
        pass
    hs = hide_stale.endswith(("on", "true", "1", "yes"))
    he = hide_expired.endswith(("on", "true", "1", "yes"))
    sb = sort_by if sort_by in search_svc.SORT_OPTIONS else "newest"
    okpd2_val = okpd2.strip() if okpd2 else ""

    search_svc.save_search_settings({
        "period_days": str(pd),
        "sort_by": sb,
        "hide_stale": hs,
        "hide_expired": he,
        "region_code": region_code.strip(),
        "okpd2": okpd2_val,
    })

    result = await search_svc.search_by_keyword(
        query,
        page=pg,
        price_from=pf,
        price_to=pt,
        region_code=region_code.strip(),
        period_days=pd,
        hide_stale=hs,
        hide_expired=he,
        sort_by=sb,
        okpd2=okpd2_val,
    )
    return templates.TemplateResponse(
        "search_result.html",
        {
            "request": request,
            "result": result,
            "regions": search_svc.REGIONS,
            "period_options": search_svc.PERIOD_OPTIONS,
            "sort_options": search_svc.SORT_OPTIONS,
            "okpd2_groups": search_svc.OKPD2_GROUPS,
        },
    )


@router.post("/more", response_class=HTMLResponse)
async def load_more(
    request: Request,
    query: str = Form(...),
    price_from: str = Form(""),
    price_to: str = Form(""),
    region_code: str = Form(""),
    period_days: str = Form("14"),
    hide_stale: str = Form("on"),
    hide_expired: str = Form("on"),
    sort_by: str = Form("newest"),
    okpd2: str = Form(""),
    page: str = Form("2"),
):
    query = query.strip()
    pf = 0.0
    pt = 0.0
    try:
        pf = float(price_from.replace(",", ".")) if price_from.strip() else 0.0
    except ValueError:
        pass
    try:
        pt = float(price_to.replace(",", ".")) if price_to.strip() else 0.0
    except ValueError:
        pass
    pg = 2
    try:
        pg = int(page) if page else 2
    except ValueError:
        pass
    pd = 14
    try:
        pd = int(period_days) if period_days else 14
    except ValueError:
        pass
    hs = hide_stale.endswith(("on", "true", "1", "yes"))
    he = hide_expired.endswith(("on", "true", "1", "yes"))
    sb = sort_by if sort_by in search_svc.SORT_OPTIONS else "newest"
    okpd2_val = okpd2.strip() if okpd2 else ""

    result = await search_svc.search_by_keyword(
        query,
        page=pg,
        price_from=pf,
        price_to=pt,
        region_code=region_code.strip(),
        period_days=pd,
        hide_stale=hs,
        hide_expired=he,
        sort_by=sb,
        okpd2=okpd2_val,
    )
    return templates.TemplateResponse(
        "search_cards.html",
        {
            "request": request,
            "result": result,
        },
    )

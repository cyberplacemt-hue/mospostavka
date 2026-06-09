"""Каталог товаров — ОКПД2, себестоимость, логистика."""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse

from app.template_engine import templates

from app.services import db

router = APIRouter()
log = logging.getLogger(__name__)


@router.get("/", response_class=HTMLResponse)
async def page(request: Request):
    products = await asyncio.to_thread(db.list_products)
    return templates.TemplateResponse(
        "products.html",
        {"request": request, "products": products},
    )


@router.post("/add", response_class=HTMLResponse)
async def add(
    request: Request,
    name: str = Form(...),
    okpd2: str = Form(""),
    cost_price: str = Form("0"),
    logistics: str = Form("0"),
    notes: str = Form(""),
):
    try:
        cp = float(cost_price.replace(" ", "").replace(",", ".") or "0")
        log_cost = float(logistics.replace(" ", "").replace(",", ".") or "0")
    except ValueError:
        raise HTTPException(400, "Некорректная сумма")
    await asyncio.to_thread(db.add_product, name.strip(), okpd2.strip(), cp, log_cost, notes.strip())
    return await page(request)


@router.post("/delete", response_class=HTMLResponse)
async def delete_entry(request: Request, product_id: int = Form(...)):
    await asyncio.to_thread(db.delete_product, product_id)
    return await page(request)

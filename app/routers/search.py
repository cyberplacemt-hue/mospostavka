"""Поиск закупок по ключевым словам."""
from __future__ import annotations

import logging
from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from app.services import search as search_svc

router = APIRouter()
TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
log = logging.getLogger(__name__)


@router.get("/", response_class=HTMLResponse)
async def page(request: Request):
    return templates.TemplateResponse("search.html", {"request": request})


@router.post("/find", response_class=HTMLResponse)
async def find(
    request: Request,
    query: str = Form(...),
):
    query = query.strip()
    result = await search_svc.search_by_keyword(query, limit=20)
    return templates.TemplateResponse(
        "search_result.html",
        {"request": request, "result": result},
    )

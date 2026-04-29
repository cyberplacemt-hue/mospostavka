"""Модуль 3: Калькулятор маржи и аукционной стратегии для АУСН."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from app.services import ausn

router = APIRouter()
TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))


def _d(value: str | float | int, default: str = "0") -> Decimal:
    try:
        return Decimal(str(value).replace(",", ".").replace(" ", "") or default)
    except (InvalidOperation, AttributeError):
        return Decimal(default)


@router.get("/", response_class=HTMLResponse)
async def page(request: Request):
    return templates.TemplateResponse("calculator.html", {"request": request})


@router.post("/compute", response_class=HTMLResponse)
async def compute(
    request: Request,
    nmck: str = Form("0"),
    bid_price: str = Form("0"),
    cost: str = Form("0"),
    logistics: str = Form("0"),
    other_expenses: str = Form("0"),
    bid_security_pct: str = Form("1"),
    contract_security_pct: str = Form("5"),
    regime: str = Form("ausn_income"),
    target_profit: str = Form("0"),
    has_employees: str = Form(""),
    entity: str = Form("ip"),
):
    has_emp = has_employees in ("on", "true", "1", "yes")
    if entity not in ("ip", "ooo"):
        entity = "ip"

    economics = ausn.TenderEconomics(
        revenue=_d(bid_price),
        cost=_d(cost),
        logistics=_d(logistics),
        other_expenses=_d(other_expenses),
        bid_security_pct=_d(bid_security_pct),
        contract_security_pct=_d(contract_security_pct),
        nmck=_d(nmck),
        regime=regime,
    )
    break_even = ausn.break_even_price(
        economics.cost,
        economics.logistics,
        economics.other_expenses,
        regime,
        target_profit=_d(target_profit),
    )
    strategy = ausn.auction_strategy(economics.nmck, break_even) if economics.nmck > 0 else []

    return templates.TemplateResponse(
        "calculator_result.html",
        {
            "request": request,
            "economics": economics,
            "break_even": break_even,
            "strategy": strategy,
            "regime": regime,
            "has_employees": has_emp,
            "entity": entity,
        },
    )

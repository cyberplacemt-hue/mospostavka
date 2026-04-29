"""Расчёты по АУСН.

break_even_price поддерживает все режимы налогообложения:
- АУСН «Доходы» 8%, АУСН «Д-Р» 20%, УСН «Доходы» 6%, УСН «Д-Р» 15%, ОСНО, ПСН 6%.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

ROUND = Decimal("0.01")


def _money(value: Decimal | float | int | str) -> Decimal:
    try:
        d = Decimal(str(value))
        if d.is_nan() or d.is_infinite():
            return Decimal("0")
        try:
            return d.quantize(ROUND, rounding=ROUND_HALF_UP)
        except Exception:
            return Decimal(str(round(float(d), 2)))
    except Exception:
        return Decimal("0")


@dataclass
class TenderEconomics:
    revenue: Decimal
    cost: Decimal
    logistics: Decimal
    other_expenses: Decimal
    bid_security_pct: Decimal
    contract_security_pct: Decimal
    nmck: Decimal
    regime: str

    @property
    def total_expenses(self) -> Decimal:
        return self.cost + self.logistics + self.other_expenses

    def tax(self) -> Decimal:
        if self.regime in ("ausn_income", "income"):
            return _money(self.revenue * Decimal("0.08"))
        if self.regime == "ausn_dr":
            base = max(self.revenue - self.total_expenses, Decimal("0"))
            return _money(max(base * Decimal("0.20"), self.revenue * Decimal("0.03")))
        if self.regime == "usn_income":
            return _money(self.revenue * Decimal("0.06"))
        if self.regime == "usn_dr":
            base = max(self.revenue - self.total_expenses, Decimal("0"))
            return _money(max(base * Decimal("0.15"), self.revenue * Decimal("0.01")))
        if self.regime == "osno":
            base = max(self.revenue - self.total_expenses, Decimal("0"))
            from app.services.tax_calculator import _ndfl
            return _money(_ndfl(base))
        if self.regime == "psn":
            return _money(self.revenue * Decimal("0.06"))
        base = max(self.revenue - self.total_expenses, Decimal("0"))
        normal = base * Decimal("0.20")
        minimum = self.revenue * Decimal("0.03")
        return _money(max(normal, minimum))

    def profit(self) -> Decimal:
        return _money(self.revenue - self.total_expenses - self.tax())

    def margin_pct(self) -> Decimal:
        if self.revenue == 0:
            return Decimal("0")
        return _money((self.profit() / self.revenue) * Decimal("100"))

    def bid_security_amount(self) -> Decimal:
        return _money(self.nmck * self.bid_security_pct / Decimal("100"))

    def contract_security_amount(self) -> Decimal:
        return _money(self.revenue * self.contract_security_pct / Decimal("100"))


def break_even_price(
    cost: Decimal,
    logistics: Decimal,
    other_expenses: Decimal,
    regime: str,
    target_profit: Decimal = Decimal("0"),
) -> Decimal:
    expenses = cost + logistics + other_expenses

    if regime in ("ausn_income", "income"):
        return _money((target_profit + expenses) / Decimal("0.92"))

    if regime in ("ausn_dr", "income_minus_expenses"):
        candidate_normal = (target_profit + expenses * Decimal("0.80")) / Decimal("0.80")
        candidate_minimum = (target_profit + expenses) / Decimal("0.97")
        return _money(max(candidate_normal, candidate_minimum))

    if regime == "usn_income":
        return _money((target_profit + expenses) / Decimal("0.94"))

    if regime in ("usn_dr", "income_minus_expenses_usn"):
        candidate_normal = (target_profit + expenses * Decimal("0.85")) / Decimal("0.85")
        candidate_minimum = (target_profit + expenses) / Decimal("0.99")
        return _money(max(candidate_normal, candidate_minimum))

    if regime == "osno":
        return _money((target_profit + expenses) / Decimal("0.80"))

    if regime == "psn":
        return _money((target_profit + expenses) / Decimal("0.94"))

    return _money((target_profit + expenses) / Decimal("0.92"))


def auction_strategy(nmck: Decimal, break_even: Decimal, step_pct: Decimal = Decimal("0.5")) -> list[dict]:
    if nmck <= 0 or break_even is None or break_even <= 0:
        return []
    step = _money(nmck * step_pct / Decimal("100"))
    if step <= 0:
        return []
    rows = []
    current = nmck
    pct_total = Decimal("0")
    safety_count = 0
    while current >= break_even and safety_count < 200:
        rows.append({
            "price": _money(current),
            "discount_pct": _money(pct_total),
        })
        current -= step
        pct_total += step_pct
        safety_count += 1
    if rows and rows[-1]["price"] != _money(break_even):
        last_pct = ((nmck - break_even) / nmck) * Decimal("100")
        rows.append({
            "price": _money(break_even),
            "discount_pct": _money(last_pct),
            "is_break_even": True,
        })
    return rows

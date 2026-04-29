"""Расчёт налогов по всем применимым режимам.

Поддерживаемые режимы:
  ausn_income  — АУСН «Доходы» 8%
  ausn_dr      — АУСН «Доходы−Расходы» 20% (мин. 3%)
  usn_income   — УСН «Доходы» 6%
  usn_dr       — УСН «Доходы−Расходы» 15% (мин. 1%)
  osno         — ОСНО (НДФЛ + НДС)
  psn          — Патент (ПСН)

Страховые взносы ИП:
  - АУСН: 0 ₽
  - УСН/ОСНО/ПСН с сотрудниками: 30.2% от ФОТ + фиксированные 53 388 ₽ (2025)
  - УСН/ОСНО/ПСН без сотрудников: только фиксированные 53 388 ₽
"""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

ROUND = Decimal("0.01")
AUSN_REVENUE_LIMIT = Decimal("60_000_000")

FIXED_INSURANCE = Decimal("53_388")
EMPLOYEE_INSURANCE_RATE = Decimal("0.302")
PSN_INSURANCE_REDUCTION = Decimal("0.50")


def _m(value: Decimal | float | int) -> Decimal:
    return Decimal(str(value)).quantize(ROUND, rounding=ROUND_HALF_UP)


def _ndfl(taxable: Decimal) -> Decimal:
    """5-ступенчатый НДФЛ 2025."""
    brackets = [
        (Decimal("2_400_000"), Decimal("0.13")),
        (Decimal("2_600_000"), Decimal("0.15")),
        (Decimal("3_000_000"), Decimal("0.18")),
        (Decimal("5_000_000"), Decimal("0.20")),
        (None, Decimal("0.22")),
    ]
    tax = Decimal("0")
    remaining = taxable
    for limit, rate in brackets:
        if remaining <= 0:
            break
        if limit is None:
            tax += _m(remaining * rate)
            break
        chunk = min(remaining, limit)
        tax += _m(chunk * rate)
        remaining -= chunk
        taxable -= chunk
    return tax


def _insurance(has_employees: bool, payroll: Decimal = Decimal("0")) -> Decimal:
    fixed = FIXED_INSURANCE
    if has_employees:
        return _m(fixed + payroll * EMPLOYEE_INSURANCE_RATE)
    return fixed


def calc_ausn_income(revenue: Decimal, has_employees: bool, payroll: Decimal = Decimal("0")) -> dict:
    if revenue > AUSN_REVENUE_LIMIT:
        return {"error": f"Выручка {revenue} превышает лимит АУСН {AUSN_REVENUE_LIMIT}"}
    tax = _m(revenue * Decimal("0.08"))
    ins = Decimal("0")
    total_deductions = _m(tax + ins)
    return {"tax": tax, "insurance": ins, "total_deductions": total_deductions}


def calc_ausn_dr(revenue: Decimal, expenses: Decimal, has_employees: bool, payroll: Decimal = Decimal("0")) -> dict:
    if revenue > AUSN_REVENUE_LIMIT:
        return {"error": f"Выручка {revenue} превышает лимит АУСН {AUSN_REVENUE_LIMIT}"}
    base = max(revenue - expenses, Decimal("0"))
    normal = _m(base * Decimal("0.20"))
    minimum = _m(revenue * Decimal("0.03"))
    tax = max(normal, minimum)
    ins = Decimal("0")
    total_deductions = _m(tax + ins)
    return {"tax": tax, "insurance": ins, "total_deductions": total_deductions}


def calc_usn_income(revenue: Decimal, has_employees: bool, payroll: Decimal = Decimal("0")) -> dict:
    tax = _m(revenue * Decimal("0.06"))
    ins = _insurance(has_employees, payroll)
    reduction = min(ins, tax)
    tax_after = _m(tax - reduction)
    total_deductions = _m(tax_after + ins)
    return {"tax": tax_after, "insurance": ins, "total_deductions": total_deductions}


def calc_usn_dr(revenue: Decimal, expenses: Decimal, has_employees: bool, payroll: Decimal = Decimal("0")) -> dict:
    base = max(revenue - expenses, Decimal("0"))
    normal = _m(base * Decimal("0.15"))
    minimum = _m(revenue * Decimal("0.01"))
    tax = max(normal, minimum)
    ins = _insurance(has_employees, payroll)
    reduction = min(ins, tax)
    tax_after = _m(tax - reduction)
    total_deductions = _m(tax_after + ins)
    return {"tax": tax_after, "insurance": ins, "total_deductions": total_deductions}


def calc_osno(revenue: Decimal, expenses: Decimal, has_employees: bool, payroll: Decimal = Decimal("0")) -> dict:
    profit = max(revenue - expenses, Decimal("0"))
    ndfl = _ndfl(profit)
    nds = _m(revenue * Decimal("0.20"))
    ins = _insurance(has_employees, payroll)
    total_deductions = _m(ndfl + nds + ins)
    return {"ndfl": ndfl, "nds": nds, "insurance": ins, "total_deductions": total_deductions}


def calc_psn(revenue: Decimal, patent_cost: Decimal, has_employees: bool, payroll: Decimal = Decimal("0")) -> dict:
    tax = patent_cost
    ins = _insurance(has_employees, payroll)
    reduction = min(_m(ins * PSN_INSURANCE_REDUCTION), tax)
    tax_after = _m(tax - reduction)
    total_deductions = _m(tax_after + ins)
    return {"tax": tax_after, "insurance": ins, "total_deductions": total_deductions}


def compare_all(
    revenue: Decimal,
    expenses: Decimal,
    has_employees: bool = False,
    payroll: Decimal = Decimal("0"),
    patent_cost: Decimal = Decimal("0"),
) -> list[dict]:
    regimes = []
    regimes.append({"regime": "ausn_income", **calc_ausn_income(revenue, has_employees, payroll)})
    regimes.append({"regime": "ausn_dr", **calc_ausn_dr(revenue, expenses, has_employees, payroll)})
    regimes.append({"regime": "usn_income", **calc_usn_income(revenue, has_employees, payroll)})
    regimes.append({"regime": "usn_dr", **calc_usn_dr(revenue, expenses, has_employees, payroll)})
    regimes.append({"regime": "osno", **calc_osno(revenue, expenses, has_employees, payroll)})
    regimes.append({"regime": "psn", **calc_psn(revenue, patent_cost, has_employees, payroll)})
    return [r for r in regimes if "error" not in r]

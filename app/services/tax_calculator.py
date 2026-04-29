"""Калькулятор налогов для всех режимов налогообложения РФ 2026 (ИП + ООО).

Режимы, применимые для участия в тендерах:
- АУСН: 8% доходы / 20% Д-Р (мин 3%), только ИП, взносы 0, лимит 60М, до 5 работников
- УСН Доходы: 6%, взносы уменьшают налог (ИП без раб. — 100%, с раб./ООО — 50%)
- УСН Д-Р: 15% (мин 1% дохода), взносы в расходы
- ОСНО: НДФЛ 5-ступенчатая прогрессивная шкала (с 2025) / Налог на прибыль + НДС
- ПСН: 6% от потенциального дохода, только ИП по видам деятельности

Страховые взносы ИП 2026:
- Фиксированные: 53 388 ₽ (ОПС 43 269 + ОМС 10 119)
- 1% с дохода свыше 300 000 ₽
- Максимальные: 268 010 ₽

НДФЛ прогрессивная шкала с 01.01.2025 (ФЗ-176):
- 13% до 2 400 000
- 15% от 2 400 001 до 5 000 000
- 18% от 5 000 001 до 20 000 000
- 20% от 20 000 001 до 50 000 000
- 22% свыше 50 000 000
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
from typing import Optional

ROUND = Decimal("0.01")


def _m(value: Decimal | float | int | str) -> Decimal:
    try:
        d = Decimal(str(value))
        if d.is_nan() or d.is_infinite():
            return Decimal("0")
        try:
            return d.quantize(ROUND, rounding=ROUND_HALF_UP)
        except InvalidOperation:
            return Decimal(str(round(float(d), 2)))
    except (InvalidOperation, ValueError, TypeError):
        try:
            return Decimal(str(round(float(str(value)), 2)))
        except Exception:
            return Decimal("0")


IP_FIXED_CONTRIBUTIONS_2026 = Decimal("53388")
IP_1PCT_THRESHOLD = Decimal("300000")
IP_MAX_CONTRIBUTIONS = Decimal("268010")

AUSN_REVENUE_LIMIT = Decimal("60000000")
AUSN_MAX_EMPLOYEES = 5

NDFL_BRACKETS_2025 = [
    (Decimal("2400000"), Decimal("0.13")),
    (Decimal("5000000"), Decimal("0.15")),
    (Decimal("20000000"), Decimal("0.18")),
    (Decimal("50000000"), Decimal("0.20")),
    (None, Decimal("0.22")),
]


def _ndfl(base: Decimal) -> Decimal:
    tax = Decimal("0")
    prev_limit = Decimal("0")
    for limit, rate in NDFL_BRACKETS_2025:
        if limit is not None:
            bracket = min(base, limit) - prev_limit
        else:
            bracket = base - prev_limit
        if bracket > 0:
            tax += _m(bracket * rate)
        if limit is not None and base <= limit:
            break
        if limit is not None:
            prev_limit = limit
    return tax


@dataclass
class TaxResult:
    regime_key: str
    regime_name: str
    entity: str
    tax: Decimal
    insurance: Decimal
    total_deductions: Decimal
    net_profit: Decimal
    margin_pct: Decimal
    notes: str
    is_available: bool


def ip_insurance(revenue: Decimal, annual_revenue: Decimal = Decimal("0")) -> Decimal:
    if annual_revenue > 0:
        base = annual_revenue
    else:
        base = revenue
    extra = max(base - IP_1PCT_THRESHOLD, Decimal("0")) * Decimal("0.01")
    return _m(min(IP_FIXED_CONTRIBUTIONS_2026 + _m(extra), IP_MAX_CONTRIBUTIONS))


def calc_all(
    revenue: Decimal,
    expenses: Decimal,
    entity: str = "ip",
    has_employees: bool = False,
    vat_rate: Decimal = Decimal("20"),
    patent_income: Decimal = Decimal("0"),
    annual_revenue: Decimal = Decimal("0"),
) -> list[TaxResult]:
    results = []
    for fn in [_ausn_income, _ausn_dr, _usn_income, _usn_dr, _osno, _psn]:
        r = fn(revenue, expenses, entity, has_employees, vat_rate, patent_income, annual_revenue)
        results.append(r)
    return results


def _ausn_income(rev, exp, entity, has_emp, vat, pat, ann_rev):
    if entity != "ip":
        return TaxResult("ausn_income", "АУСН «Доходы» 8%", entity,
                         Decimal("0"), Decimal("0"), Decimal("0"), Decimal("0"), Decimal("0"),
                         "Только для ИП", False)
    eff_rev = ann_rev if ann_rev > 0 else rev
    over_limit = eff_rev > AUSN_REVENUE_LIMIT
    tax = _m(rev * Decimal("0.08"))
    ins = Decimal("0")
    net = _m(rev - exp - tax)
    margin = _m(net / rev * 100) if rev > 0 else Decimal("0")
    avail = not over_limit and (not has_emp or True)
    note = "Взносы 0 ₽, лимит 60М ₽/год, до 5 раб., безналичные расчёты"
    if over_limit:
        note += " ⚠ Превышен лимит дохода 60М"
    return TaxResult("ausn_income", "АУСН «Доходы» 8%", entity,
                     tax, ins, _m(tax + ins), net, margin, note, avail)


def _ausn_dr(rev, exp, entity, has_emp, vat, pat, ann_rev):
    if entity != "ip":
        return TaxResult("ausn_dr", "АУСН «Д-Р» 20%", entity,
                         Decimal("0"), Decimal("0"), Decimal("0"), Decimal("0"), Decimal("0"),
                         "Только для ИП", False)
    eff_rev = ann_rev if ann_rev > 0 else rev
    over_limit = eff_rev > AUSN_REVENUE_LIMIT
    base = max(rev - exp, Decimal("0"))
    normal = base * Decimal("0.20")
    minimum = rev * Decimal("0.03")
    tax = _m(max(normal, minimum))
    ins = Decimal("0")
    net = _m(rev - exp - tax)
    margin = _m(net / rev * 100) if rev > 0 else Decimal("0")
    avail = not over_limit
    note = "Мин. налог 3% от дохода, взносы 0 ₽"
    if over_limit:
        note += " ⚠ Превышен лимит дохода 60М"
    return TaxResult("ausn_dr", "АУСН «Доходы−Расходы» 20%", entity,
                     tax, ins, _m(tax + ins), net, margin, note, avail)


def _usn_income(rev, exp, entity, has_emp, vat, pat, ann_rev):
    tax_base = _m(rev * Decimal("0.06"))
    if entity == "ip" and not has_emp:
        ins = ip_insurance(rev, ann_rev)
        tax = max(tax_base - ins, Decimal("0"))
        note = "Взносы уменьшают налог на 100% (нет работников)"
    elif entity == "ip" and has_emp:
        ins = ip_insurance(rev, ann_rev)
        tax = max(tax_base - min(ins, tax_base / 2), tax_base / 2)
        note = "Взносы уменьшают налог до 50% (есть работники)"
    else:
        ins = Decimal("0")
        tax = tax_base
        note = "ООО: взносы за работников в расходы, налог не уменьшается"
    net = _m(rev - exp - tax - ins)
    margin = _m(net / rev * 100) if rev > 0 else Decimal("0")
    return TaxResult("usn_income", "УСН «Доходы» 6%", entity,
                     tax, ins, _m(tax + ins), net, margin, note, True)


def _usn_dr(rev, exp, entity, has_emp, vat, pat, ann_rev):
    if entity == "ip":
        ins = ip_insurance(rev, ann_rev)
    else:
        ins = Decimal("0")
    total_exp = exp + ins
    base = max(rev - total_exp, Decimal("0"))
    normal = _m(base * Decimal("0.15"))
    minimum = _m(rev * Decimal("0.01"))
    tax = max(normal, minimum)
    net = _m(rev - total_exp - tax)
    margin = _m(net / rev * 100) if rev > 0 else Decimal("0")
    note = "Мин. налог 1% от дохода, взносы включены в расходы"
    return TaxResult("usn_dr", "УСН «Доходы−Расходы» 15%", entity,
                     tax, ins, _m(tax + ins), net, margin, note, True)


def _osno(rev, exp, entity, has_emp, vat, pat, ann_rev):
    if entity == "ip":
        income_tax_base = max(rev - exp, Decimal("0"))
        income_tax = _ndfl(income_tax_base)
        ins = ip_insurance(rev, ann_rev)
        tax = income_tax
        net = _m(rev - exp - tax - ins)
        note = f"НДФЛ 13-22% (прогрессивная шкала 2025) + НДС {vat}% (сверх цены)"
    else:
        profit_tax_base = max(rev - exp, Decimal("0"))
        profit_tax = _m(profit_tax_base * Decimal("0.20"))
        ins = Decimal("0")
        tax = profit_tax
        net = _m(rev - exp - tax)
        note = f"Налог на прибыль 20% + НДС {vat}% (сверх цены, взносы за работников в расходы)"
    margin = _m(net / rev * 100) if rev > 0 else Decimal("0")
    return TaxResult("osno", f"ОСНО (НДС {vat}%)", entity,
                     tax, ins, _m(tax + ins), net, margin, note, True)


def _psn(rev, exp, entity, has_emp, vat, pat, ann_rev):
    if entity != "ip":
        return TaxResult("psn", "ПСН (Патент)", entity,
                         Decimal("0"), Decimal("0"), Decimal("0"), Decimal("0"), Decimal("0"),
                         "Только для ИП", False)
    if pat <= 0:
        return TaxResult("psn", "ПСН (Патент)", entity,
                         Decimal("0"), Decimal("0"), Decimal("0"), Decimal("0"), Decimal("0"),
                         "Укажите потенциальный доход для расчёта патента", False)
    patent_tax = _m(pat * Decimal("0.06"))
    ins = ip_insurance(rev, ann_rev)
    if not has_emp:
        patent_tax = max(patent_tax - ins, Decimal("0"))
    else:
        patent_tax = max(patent_tax - min(ins, patent_tax / 2), patent_tax / 2)
    net = _m(rev - exp - patent_tax - ins)
    margin = _m(net / rev * 100) if rev > 0 else Decimal("0")
    note = "6% от потенциального дохода, взносы уменьшают налог"
    return TaxResult("psn", "ПСН (Патент) 6%", entity,
                     patent_tax, ins, _m(patent_tax + ins), net, margin, note, True)

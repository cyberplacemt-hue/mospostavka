"""Расчёты по АУСН (Автоматизированная упрощённая система налогообложения).

Источники:
- ст. 11 ФЗ-17 от 25.02.2022 (АУСН).
- Лимит 60 млн ₽ в год, ставки 8% («Доходы») и 20% («Доходы−Расходы»).
- Минимальный налог 3% от доходов на режиме «Д−Р».
- Страховые взносы ИП на АУСН — 0 ₽.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

ROUND = Decimal("0.01")


def _money(value: Decimal | float | int) -> Decimal:
    return Decimal(str(value)).quantize(ROUND, rounding=ROUND_HALF_UP)


@dataclass
class TenderEconomics:
    revenue: Decimal           # выручка по контракту (= цена выигрыша)
    cost: Decimal              # себестоимость товара/услуги
    logistics: Decimal         # логистика, упаковка, командировки
    other_expenses: Decimal    # прочие расходы (банк, ЭЦП, площадка, юрист)
    bid_security_pct: Decimal  # обеспечение заявки, % от НМЦК
    contract_security_pct: Decimal  # обеспечение контракта, % от цены
    nmck: Decimal              # начальная (максимальная) цена контракта
    regime: str                # 'income' или 'income_minus_expenses'

    @property
    def total_expenses(self) -> Decimal:
        return self.cost + self.logistics + self.other_expenses

    def tax(self) -> Decimal:
        if self.regime == "income":
            return _money(self.revenue * Decimal("0.08"))
        # income_minus_expenses: 20%, но не ниже 3% от дохода (минимальный налог)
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
    """Минимальная цена, ниже которой опускаться нельзя.

    Решаем уравнение: revenue - total_expenses - tax(revenue) = target_profit.

    - 'income' (8%): revenue·0.92 - expenses = target_profit
        → revenue = (target_profit + expenses) / 0.92
    - 'income_minus_expenses' (20%): revenue·0.80 + expenses·0.20 - expenses = target_profit
        → revenue = (target_profit + expenses·0.80) / 0.80
      Также проверяем минимальный налог 3%:
        revenue·0.97 - expenses ≥ target_profit
        → revenue ≥ (target_profit + expenses) / 0.97
    """
    expenses = cost + logistics + other_expenses
    if regime == "income":
        return _money((target_profit + expenses) / Decimal("0.92"))
    # income_minus_expenses
    candidate_normal = (target_profit + expenses * Decimal("0.80")) / Decimal("0.80")
    candidate_minimum = (target_profit + expenses) / Decimal("0.97")
    return _money(max(candidate_normal, candidate_minimum))


def auction_strategy(nmck: Decimal, break_even: Decimal, step_pct: Decimal = Decimal("0.5")) -> list[dict]:
    """Список шагов аукциона от НМЦК с шагом step_pct% до точки безубытка.

    На электронном аукционе шаг — от 0.5% до 5% от НМЦК. Берём 0.5% как осторожный.
    """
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
        # добавляем точку безубытка
        last_pct = ((nmck - break_even) / nmck) * Decimal("100")
        rows.append({
            "price": _money(break_even),
            "discount_pct": _money(last_pct),
            "is_break_even": True,
        })
    return rows

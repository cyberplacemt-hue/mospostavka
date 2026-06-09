"""Тесты для расчётов экономики тендеров (app/services/ausn.py)."""
from decimal import Decimal

import pytest

from app.services.ausn import (
    TenderEconomics,
    auction_strategy,
    break_even_price,
)


class TestTenderEconomics:
    def test_ausn_income_8pct(self):
        te = TenderEconomics(
            nmck=Decimal("1_000_000"),
            revenue=Decimal("900_000"),
            cost=Decimal("600_000"),
            logistics=Decimal("20_000"),
            other_expenses=Decimal("5_000"),
            bid_security_pct=Decimal("1.0"),
            contract_security_pct=Decimal("5.0"),
            regime="ausn_income",
        )
        assert te.tax() == Decimal("72000")
        assert te.profit() == Decimal("203000")
        assert te.margin_pct() == Decimal("22.56")

    def test_ausn_dr_20pct(self):
        te = TenderEconomics(
            nmck=Decimal("1_000_000"),
            revenue=Decimal("900_000"),
            cost=Decimal("600_000"),
            logistics=Decimal("20_000"),
            other_expenses=Decimal("5_000"),
            bid_security_pct=Decimal("1.0"),
            contract_security_pct=Decimal("5.0"),
            regime="ausn_dr",
        )
        expenses = Decimal("600_000") + Decimal("20_000") + Decimal("5_000")
        tax_base = Decimal("900_000") - expenses
        expected_tax = max(tax_base * Decimal("0.20"), Decimal("900_000") * Decimal("0.03"))
        assert te.tax() == expected_tax.quantize(Decimal("0.01"))
        assert te.profit() == Decimal("900_000") - expenses - te.tax()

    def test_usn_income_6pct(self):
        te = TenderEconomics(
            nmck=Decimal("500_000"),
            revenue=Decimal("500_000"),
            cost=Decimal("300_000"),
            logistics=Decimal("10_000"),
            other_expenses=Decimal("2_000"),
            bid_security_pct=Decimal("1.0"),
            contract_security_pct=Decimal("5.0"),
            regime="usn_income",
        )
        assert te.tax() == Decimal("30000")

    def test_osno_ip(self):
        te = TenderEconomics(
            nmck=Decimal("1_000_000"),
            revenue=Decimal("1_000_000"),
            cost=Decimal("600_000"),
            logistics=Decimal("20_000"),
            other_expenses=Decimal("5_000"),
            bid_security_pct=Decimal("1.0"),
            contract_security_pct=Decimal("5.0"),
            regime="osno",
        )
        assert te.tax() > 0
        assert te.profit() > 0

    def test_psn(self):
        te = TenderEconomics(
            nmck=Decimal("1_000_000"),
            revenue=Decimal("1_000_000"),
            cost=Decimal("600_000"),
            logistics=Decimal("20_000"),
            other_expenses=Decimal("5_000"),
            bid_security_pct=Decimal("1.0"),
            contract_security_pct=Decimal("5.0"),
            regime="psn",
        )
        # Патент — фиксированная сумма (зависит от вида деятельности и региона)
        assert te.tax() >= 0

    def test_negative_profit(self):
        te = TenderEconomics(
            nmck=Decimal("100_000"),
            revenue=Decimal("80_000"),
            cost=Decimal("90_000"),
            logistics=Decimal("5_000"),
            other_expenses=Decimal("2_000"),
            bid_security_pct=Decimal("1.0"),
            contract_security_pct=Decimal("5.0"),
            regime="ausn_income",
        )
        assert te.profit() < 0

    def test_securities(self):
        te = TenderEconomics(
            nmck=Decimal("1_000_000"),
            revenue=Decimal("900_000"),
            cost=Decimal("600_000"),
            logistics=Decimal("20_000"),
            other_expenses=Decimal("5_000"),
            bid_security_pct=Decimal("2.0"),
            contract_security_pct=Decimal("10.0"),
            regime="ausn_income",
        )
        assert te.bid_security_amount() == Decimal("20000")
        assert te.contract_security_amount() == Decimal("90000")


class TestBreakEven:
    def test_basic(self):
        be = break_even_price(
            cost=Decimal("500_000"),
            logistics=Decimal("20_000"),
            other_expenses=Decimal("5_000"),
            regime="ausn_income",
            target_profit=Decimal("100_000"),
        )
        # (525_000 + 100_000) / (1 - 0.08)
        expected = Decimal("625_000") / Decimal("0.92")
        assert abs(be - expected) < Decimal("0.01")

    def test_zero_target(self):
        be = break_even_price(
            cost=Decimal("500_000"),
            logistics=Decimal("20_000"),
            other_expenses=Decimal("5_000"),
            regime="ausn_income",
            target_profit=Decimal("0"),
        )
        assert be > 0


class TestAuctionStrategy:
    def test_green_zone(self):
        strategy = auction_strategy(
            nmck=Decimal("1_000_000"),
            break_even=Decimal("700_000"),
        )
        assert isinstance(strategy, list)
        assert len(strategy) > 0
        assert strategy[0]["price"] == Decimal("1000000.00")
        # break_even совпадает с шагом → последняя строка уже 700_000
        assert strategy[-1]["price"] == Decimal("700000.00")

    def test_green_zone_with_explicit_break_even(self):
        strategy = auction_strategy(
            nmck=Decimal("1_000_000"),
            break_even=Decimal("707_000"),
        )
        assert isinstance(strategy, list)
        assert strategy[-1]["price"] == Decimal("707000.00")
        assert strategy[-1].get("is_break_even") is True

    def test_break_even_above_nmck(self):
        strategy = auction_strategy(
            nmck=Decimal("500_000"),
            break_even=Decimal("600_000"),
        )
        assert strategy == []

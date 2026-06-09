"""Тесты для утилит обработки текста (app/services/text_utils.py)."""
import pytest

from app.services.text_utils import _clean, _parse_money


class TestParseMoney:
    def test_plain_number(self):
        assert _parse_money("1500000") == 1_500_000

    def test_with_spaces(self):
        assert _parse_money("1 500 000") == 1_500_000

    def test_rubles_suffix(self):
        assert _parse_money("1 500 000 (рублей)") == 1_500_000

    def test_rur_suffix(self):
        assert _parse_money("1500000 RUR") == 1_500_000

    def test_none(self):
        assert _parse_money(None) == 0

    def test_empty(self):
        assert _parse_money("") == 0

    def test_decimal_comma(self):
        assert _parse_money("1500,50") == 1500.5

    def test_decimal_dot(self):
        assert _parse_money("1500.50") == 1500.5


class TestClean:
    def test_basic(self):
        assert _clean("  hello  world  ") == "hello world"

    def test_multiple_spaces(self):
        assert _clean("a    b     c") == "a b c"

    def test_tabs(self):
        assert _clean("a\tb\tc") == "a b c"

    def test_newlines(self):
        assert _clean("a\nb\nc") == "a b c"

    def test_empty(self):
        assert _clean("") == ""

    def test_none(self):
        assert _clean(None) == ""

    def test_html_tags(self):
        assert _clean("<p>hello</p>") == "hello"

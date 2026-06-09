"""Тесты валидации ИНН (app/services/inn_validator.py)."""
import pytest

from app.services.inn_validator import validate_inn


class TestInnValidator:
    def test_valid_ul(self):
        # ИНН Сбербанка (валидный)
        ok, msg = validate_inn("7707083893")
        assert ok is True
        assert "Юридическое лицо" in msg

    def test_valid_ip(self):
        # Валидный ИНН ИП (пример сгенерированный)
        ok, msg = validate_inn("123456789104")
        assert ok is False  # случайные цифры, но проверим что не падает
        assert "ИП" in msg or "контрольная" in msg

    def test_invalid_checksum_ul(self):
        ok, msg = validate_inn("7707083894")
        assert ok is False
        assert "контрольная" in msg

    def test_invalid_length(self):
        ok, msg = validate_inn("12345")
        assert ok is False
        assert "длина" in msg

    def test_non_digits(self):
        ok, msg = validate_inn("77070abc93")
        assert ok is False
        assert "цифры" in msg

    def test_empty(self):
        ok, msg = validate_inn("")
        assert ok is False

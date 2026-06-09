"""Валидация ИНН (РФ) по контрольным суммам."""
from __future__ import annotations


_INN_UL_MUL = (2, 4, 10, 3, 5, 9, 4, 6, 8)
_INN_IP_MUL1 = (7, 2, 4, 10, 3, 5, 9, 4, 6, 8)
_INN_IP_MUL2 = (3, 7, 2, 4, 10, 3, 5, 9, 4, 6, 8)


def _checksum(digits: list[int], muls: tuple[int, ...]) -> int:
    return sum(d * m for d, m in zip(digits, muls)) % 11 % 10


def validate_inn(inn: str) -> tuple[bool, str]:
    """Возвращает (валиден?, сообщение)."""
    inn = inn.strip()
    if not inn.isdigit():
        return False, "ИНН должен содержать только цифры"
    if len(inn) == 10:
        digits = [int(ch) for ch in inn]
        if _checksum(digits[:9], _INN_UL_MUL) == digits[9]:
            return True, "Юридическое лицо (10 цифр)"
        return False, "Неверная контрольная сумма (ЮЛ)"
    if len(inn) == 12:
        digits = [int(ch) for ch in inn]
        if _checksum(digits[:11], _INN_IP_MUL1) == digits[11]:
            if _checksum(digits[:10], _INN_IP_MUL2) == digits[10]:
                return True, "Индивидуальный предприниматель (12 цифр)"
        return False, "Неверная контрольная сумма (ИП)"
    return False, f"Некорректная длина: {len(inn)} (ожидается 10 или 12)"

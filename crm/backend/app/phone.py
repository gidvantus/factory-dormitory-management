"""Сравнение телефонов физических лиц в CRM."""

import re


def normalize_phone(phone: str) -> str:
    """Вернуть цифры для поиска дублей, сохранив исходный номер для показа."""
    digits = re.sub(r"\D", "", phone)
    if len(digits) == 10:
        return "7" + digits
    if len(digits) == 11 and digits.startswith("8"):
        return "7" + digits[1:]
    return digits

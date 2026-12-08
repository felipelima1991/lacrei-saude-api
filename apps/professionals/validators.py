"""Validação e normalização do contato do profissional (e-mail OU telefone brasileiro)."""

import re

from django.core.exceptions import ValidationError
from django.core.validators import validate_email

_NON_DIGITS = re.compile(r"\D")
# DDD 11 a 99 (não começa com 0) + fixo (8 dígitos, inicia 2 a 5) ou celular (9 dígitos, inicia 9).
_BR_PHONE = re.compile(r"^[1-9][1-9](?:[2-5]\d{7}|9\d{8})$")
_PHONE_CHARS = re.compile(r"^[\d\s()+\-.]+$")
_COUNTRY_CODE = "55"
_LOCAL_LENGTHS = {10, 11}


def normalize_contact(value: str) -> str:
    """Retorna o contato canônico: e-mail em minúsculas ou telefone em E.164 (+55...).

    Raises:
        ValidationError: se não for e-mail nem telefone brasileiro válido.
    """
    value = value.strip()

    if "@" in value:
        email = value.lower()
        try:
            validate_email(email)
        except ValidationError as exc:
            raise ValidationError("Informe um e-mail válido.", code="invalid_email") from exc
        return email

    if not _PHONE_CHARS.match(value):
        raise ValidationError(
            "Informe um e-mail ou telefone válido (ex.: +55 11 91234-5678).",
            code="invalid_contact",
        )

    digits = _NON_DIGITS.sub("", value)
    if digits.startswith(_COUNTRY_CODE) and len(digits) - len(_COUNTRY_CODE) in _LOCAL_LENGTHS:
        digits = digits[len(_COUNTRY_CODE) :]
    if not _BR_PHONE.match(digits):
        raise ValidationError(
            "Telefone inválido. Use DDD + número (ex.: 11 91234-5678).", code="invalid_phone"
        )
    return f"+{_COUNTRY_CODE}{digits}"

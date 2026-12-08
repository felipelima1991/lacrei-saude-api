"""CPF: validação dos dígitos verificadores, normalização e mascaramento."""

import re

from django.core.exceptions import ValidationError

_NON_DIGITS = re.compile(r"\D")
_CPF_FORMAT = re.compile(r"^\d{3}\.?\d{3}\.?\d{3}-?\d{2}$")
CPF_LENGTH = 11


def _check_digit(digits: str) -> str:
    weight = len(digits) + 1
    total = sum(int(d) * (weight - i) for i, d in enumerate(digits))
    remainder = (total * 10) % 11
    return "0" if remainder == 10 else str(remainder)  # noqa: PLR2004


def normalize_cpf(value: str) -> str:
    """Retorna o CPF só com dígitos (11). Aceita com ou sem pontuação.

    Raises:
        ValidationError: formato inválido, sequência repetida ou dígito verificador errado.
    """
    value = value.strip()
    if not _CPF_FORMAT.match(value):
        raise ValidationError("CPF deve ter 11 dígitos (ex.: 123.456.789-09).", code="invalid_cpf")

    digits = _NON_DIGITS.sub("", value)
    # 000.000.000-00, 111.111.111-11 etc. passam no cálculo, mas são inválidos.
    if digits == digits[0] * CPF_LENGTH:
        raise ValidationError("CPF inválido.", code="invalid_cpf")

    expected = digits[:9]
    expected += _check_digit(expected)
    expected += _check_digit(expected)
    if digits != expected:
        raise ValidationError("CPF inválido.", code="invalid_cpf")
    return digits


def mask_cpf(digits: str) -> str:
    """`12345678909` -> `***.456.789-**` (padrão de anonimização usado pelo governo federal)."""
    return f"***.{digits[3:6]}.{digits[6:9]}-**"

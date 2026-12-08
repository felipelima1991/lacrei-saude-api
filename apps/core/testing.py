"""Fábricas e base de testes compartilhadas entre os apps.

Fábricas simples em vez de factory_boy: poucos modelos, zero dependência extra e
leitura direta do que cada teste cria.
"""

import itertools
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from apps.appointments.models import Appointment
from apps.patients.models import Patient
from apps.professionals.models import Professional

_seq = itertools.count(1)
TEST_PASSWORD = "Senha-De-Teste-Forte-2026!"


def valid_cpf(seed: int | None = None) -> str:
    """Gera um CPF válido (dígitos verificadores corretos) e único por chamada."""
    base = f"{(seed if seed is not None else next(_seq)) + 100_000_000:09d}"[-9:]
    digits = base
    for _ in range(2):
        weight = len(digits) + 1
        total = sum(int(d) * (weight - i) for i, d in enumerate(digits))
        remainder = (total * 10) % 11
        digits += "0" if remainder == 10 else str(remainder)  # noqa: PLR2004
    return digits


def future(days: int = 3, hours: int = 0):
    return (timezone.now() + timedelta(days=days, hours=hours)).replace(microsecond=0)


def make_professional(**overrides) -> Professional:
    n = next(_seq)
    data = {
        "social_name": f"Profissional {n}",
        "profession": "Psicologia",
        "address": f"Rua Teste, {n} - São Paulo/SP",
        "contact": f"prof{n}@lacrei.test",
        "asaas_wallet_id": f"wal-{n}",
    }
    data.update(overrides)
    return Professional.objects.create(**data)


def make_patient(**overrides) -> Patient:
    n = next(_seq)
    data = {"social_name": f"Paciente {n}", "cpf": valid_cpf(), "email": f"pac{n}@lacrei.test"}
    data.update(overrides)
    return Patient.objects.create(**data)


def make_appointment(**overrides) -> Appointment:
    data = {
        "date": future(days=next(_seq) % 300 + 1),
        "price": Decimal("150.00"),
    }
    data.update(overrides)
    data.setdefault("professional", make_professional())
    data.setdefault("patient", make_patient())
    return Appointment.objects.create(**data)


def make_user(username: str = "tester"):
    return get_user_model().objects.create_user(username=username, password=TEST_PASSWORD)


class AuthenticatedAPITestCase(APITestCase):
    """Cliente já autenticado com um JWT real (não `force_authenticate`).

    Usar o token de verdade exercita também a classe de autenticação configurada.
    """

    @classmethod
    def setUpTestData(cls):
        cls.user = make_user()

    def setUp(self):
        token = RefreshToken.for_user(self.user).access_token
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")

    def assert_error(self, response, status_code: int, code: str | None = None) -> dict:
        """Confere o formato padronizado de erro e devolve o bloco `error`."""
        self.assertEqual(response.status_code, status_code, response.content)
        self.assertEqual(response["Content-Type"], "application/json")
        error = response.json()["error"]
        self.assertEqual(set(error), {"status_code", "code", "message", "details"})
        self.assertEqual(error["status_code"], status_code)
        if code is not None:
            self.assertEqual(error["code"], code)
        return error

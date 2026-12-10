"""Camada de integração com o Asaas (anti-corruption layer).

Todo o conhecimento sobre o formato da API do Asaas (URLs, headers, nomes de campos)
vive APENAS neste módulo. O domínio conversa com a interface `PaymentGateway`, então
trocar de provedor ou ajustar um campo da API não vaza para o resto do código.

Implementações:
- `MockAsaasGateway`: padrão em dev/teste/demo. Determinístico, sem rede.
- `AsaasHttpGateway`: chamadas reais (sandbox ou produção) via httpx.

ATENÇÃO: os contratos abaixo seguem a API v3 do Asaas conforme conhecida pelo autor;
a documentação oficial (docs.asaas.com) não pôde ser consultada no ambiente de
desenvolvimento. Validar contra o sandbox antes de ativar `ASAAS_GATEWAY=http`.
"""

import logging
import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Protocol

import httpx
from django.conf import settings

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------------
# Contratos (DTOs) — o domínio só conhece estes tipos
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class CustomerData:
    name: str
    cpf: str
    email: str
    external_reference: str


@dataclass(frozen=True)
class SplitRule:
    wallet_id: str
    percent: Decimal  # percentual destinado à carteira (o restante fica com a plataforma)


@dataclass(frozen=True)
class ChargeRequest:
    customer_id: str
    billing_type: str
    value: Decimal
    due_date: date
    description: str
    external_reference: str
    split: tuple[SplitRule, ...]


@dataclass(frozen=True)
class ChargeResult:
    external_id: str
    status: str
    invoice_url: str


class PaymentGatewayError(Exception):
    """Falha ao falar com o provedor. `codes` traz apenas códigos de erro, nunca dados pessoais."""

    def __init__(self, message: str, *, codes: tuple[str, ...] = (), retryable: bool = False):
        super().__init__(message)
        self.codes = codes
        self.retryable = retryable


class PaymentGateway(Protocol):
    name: str

    def create_customer(self, customer: CustomerData) -> str: ...

    def create_charge(self, charge: ChargeRequest) -> ChargeResult: ...

    def find_charge(self, external_reference: str) -> ChargeResult | None:
        """Cobrança ativa com este externalReference, ou None. Usada para reconciliar
        depois de um timeout (a cobrança pode ter sido criada sem a resposta chegar)."""
        ...


# --------------------------------------------------------------------------
# Mock — padrão para desenvolvimento, testes e demonstração
# --------------------------------------------------------------------------
class MockAsaasGateway:
    """Simula o Asaas sem rede. Registra as chamadas para inspeção em testes."""

    name = "mock"

    def __init__(self) -> None:
        self.calls: list[tuple[str, object]] = []
        self.charges: dict[str, ChargeResult] = {}  # por externalReference

    def create_customer(self, customer: CustomerData) -> str:
        self.calls.append(("create_customer", customer))
        return f"cus_mock_{uuid.uuid4().hex[:12]}"

    def create_charge(self, charge: ChargeRequest) -> ChargeResult:
        self.calls.append(("create_charge", charge))
        external_id = f"pay_mock_{uuid.uuid4().hex[:12]}"
        result = ChargeResult(
            external_id=external_id,
            status="PENDING",
            invoice_url=f"https://mock.asaas.invalid/i/{external_id}",
        )
        self.charges[charge.external_reference] = result
        return result

    def find_charge(self, external_reference: str) -> ChargeResult | None:
        self.calls.append(("find_charge", external_reference))
        return self.charges.get(external_reference)


# --------------------------------------------------------------------------
# HTTP real
# --------------------------------------------------------------------------
class AsaasHttpGateway:
    name = "asaas"

    def __init__(self, *, base_url: str, api_key: str, client: httpx.Client | None = None):
        if not api_key:
            raise ValueError("ASAAS_API_KEY é obrigatório para o gateway HTTP.")
        self._client = client or httpx.Client(
            base_url=base_url,
            timeout=httpx.Timeout(10.0, connect=5.0),
            headers={
                "access_token": api_key,  # [Provável] header de autenticação da API v3
                "User-Agent": "lacrei-saude-api",
                "Content-Type": "application/json",
            },
        )

    def create_customer(self, customer: CustomerData) -> str:
        body = self._post(
            "/customers",
            {
                "name": customer.name,
                "cpfCnpj": customer.cpf,
                "email": customer.email,
                "externalReference": customer.external_reference,
                "notificationDisabled": True,  # a plataforma controla a comunicação
            },
        )
        return body["id"]

    def create_charge(self, charge: ChargeRequest) -> ChargeResult:
        body = self._post(
            "/payments",
            {
                "customer": charge.customer_id,
                "billingType": charge.billing_type,
                # JSON numérico (contrato do Asaas). Decimal -> float só aqui, na fronteira:
                # com 2 casas decimais a conversão é exata na representação textual.
                "value": float(charge.value),
                "dueDate": charge.due_date.isoformat(),
                "description": charge.description,
                "externalReference": charge.external_reference,
                "split": [
                    {"walletId": rule.wallet_id, "percentualValue": float(rule.percent)}
                    for rule in charge.split
                ],
            },
        )
        return ChargeResult(
            external_id=body["id"],
            status=body.get("status", "PENDING"),
            invoice_url=body.get("invoiceUrl", ""),
        )

    def find_charge(self, external_reference: str) -> ChargeResult | None:
        # O externalReference é o UUID da consulta: não é dado pessoal, pode ir na URL.
        body = self._request(
            "GET", "/payments", params={"externalReference": external_reference, "limit": 10}
        )
        active = [item for item in body.get("data", []) if not item.get("deleted")]
        if not active:
            return None
        item = active[0]
        return ChargeResult(
            external_id=item["id"],
            status=item.get("status", "PENDING"),
            invoice_url=item.get("invoiceUrl", ""),
        )

    def _post(self, path: str, payload: dict) -> dict:
        return self._request("POST", path, json=payload)

    def _request(self, method: str, path: str, **kwargs) -> dict:
        try:
            response = self._client.request(method, path, **kwargs)
        except httpx.TimeoutException as exc:
            # Timeout é ambíguo: a cobrança PODE ter sido criada. O externalReference
            # (id da consulta) permite reconciliar antes de tentar de novo.
            logger.error("asaas_timeout", extra={"path": path})
            raise PaymentGatewayError("Tempo esgotado no provedor.", retryable=True) from exc
        except httpx.HTTPError as exc:
            logger.error("asaas_unreachable", extra={"path": path})
            raise PaymentGatewayError("Provedor indisponível.", retryable=True) from exc

        if response.is_success:
            return response.json()

        codes = self._error_codes(response)
        # Loga só status e códigos de erro: o corpo pode ecoar CPF/e-mail.
        logger.warning(
            "asaas_error",
            extra={"path": path, "status_code": response.status_code, "codes": codes},
        )
        raise PaymentGatewayError(
            "O provedor recusou a operação.",
            codes=codes,
            retryable=response.status_code >= 500,  # noqa: PLR2004
        )

    @staticmethod
    def _error_codes(response: httpx.Response) -> tuple[str, ...]:
        try:
            errors = response.json().get("errors", [])
        except ValueError:
            return ()
        return tuple(str(e.get("code", "unknown")) for e in errors if isinstance(e, dict))


def get_gateway() -> PaymentGateway:
    """Fábrica: escolhe a implementação pela variável ASAAS_GATEWAY (mock | http)."""
    if settings.ASAAS_GATEWAY == "http":
        return AsaasHttpGateway(base_url=settings.ASAAS_API_URL, api_key=settings.ASAAS_API_KEY)
    return MockAsaasGateway()

"""Validação reprodutível da integração com o SANDBOX do Asaas, com evidência em JSON.

Uso (a chave nunca vai em argumento nem em arquivo versionado):

    export ASAAS_API_KEY='$aact_hmlg_...'      # chave do SANDBOX (aspas simples: tem "$")
    export DJANGO_SETTINGS_MODULE=config.settings.dev
    export DATABASE_URL=postgres://...          # banco local (passo ponta a ponta)
    python scripts/validate_asaas_sandbox.py [--wallet-id WALLET] [--output ARQUIVO.json]

`--wallet-id` é o walletId de OUTRA conta do sandbox (subconta), para testar o split.
Sem ele, as cobranças são criadas sem split e o relatório diz isso.

O que é verificado, contra o sandbox de verdade:
 1. autenticação: chave inválida → 401, sem repetição
 2. criação de cliente (CPF sintético válido, nunca impresso inteiro)
 3. criação de cobrança (com split, se houver wallet)
 4. consulta da cobrança pelo id
 5. busca pela externalReference (a base da reconciliação)
 6. erro de validação: 400 com códigos, não repetível
 7. ponta a ponta pelo PaymentService, com banco local: resposta perdida depois de criar
    → 502 → nova tentativa acha a cobrança por externalReference → UMA cobrança no Asaas
 8. webhook (local): token certo aplica o evento; token errado → 401
 9. limpeza: as cobranças criadas são removidas do sandbox

Recusa rodar fora do sandbox (URL e prefixo da chave). Sai com código 1 se algum passo
falhar. A evidência não contém a chave, o CPF nem o e-mail.
"""

import argparse
import json
import os
import sys
import time
import uuid
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402
from django.test import Client, override_settings  # noqa: E402
from django.utils import timezone  # noqa: E402

from apps.appointments.models import Appointment  # noqa: E402
from apps.core.testing import valid_cpf  # noqa: E402
from apps.patients.models import Patient  # noqa: E402
from apps.payments.models import Payment, WebhookEvent  # noqa: E402
from apps.payments.services.asaas_service import (  # noqa: E402
    AsaasHttpGateway,
    ChargeRequest,
    CustomerData,
    PaymentGatewayError,
    SplitRule,
)
from apps.payments.services.payment_service import PaymentService  # noqa: E402
from apps.professionals.models import Professional  # noqa: E402

SANDBOX_KEY_PREFIX = "$aact_hmlg_"
HTTP_UNAUTHORIZED, HTTP_BAD_REQUEST = 401, 400
WRONG_TOKEN = "token-errado"  # noqa: S105 — valor propositalmente inválido


def check(condition, detail) -> None:
    """Verificação explícita (um `assert` sumiria com `python -O`)."""
    if not condition:
        raise AssertionError(str(detail))


class Report:
    def __init__(self):
        self.steps: list[dict] = []

    def run(self, name: str, fn):
        started = time.monotonic()
        try:
            detail = fn() or {}
            ok = True
        except Exception as exc:
            detail = {"error": type(exc).__name__, "message": str(exc)[:200]}
            codes = getattr(exc, "codes", None)
            if codes:
                detail["codes"] = list(codes)
            ok = False
        elapsed = round((time.monotonic() - started) * 1000)
        self.steps.append({"step": name, "ok": ok, "ms": elapsed, **detail})
        print(f"[{'OK ' if ok else 'ERRO'}] {name} ({elapsed} ms) {json.dumps(detail)}")
        return ok


def gateway(api_key: str) -> AsaasHttpGateway:
    return AsaasHttpGateway(
        base_url=settings.ASAAS_API_URL,
        api_key=api_key,
        timeout=settings.ASAAS_TIMEOUT_SECONDS,
        connect_timeout=settings.ASAAS_CONNECT_TIMEOUT_SECONDS,
        max_retries=settings.ASAAS_MAX_RETRIES,
    )


class LostResponseOnce:
    """Envolve o gateway real: na primeira criação de cobrança, a cobrança É criada no
    Asaas, mas a resposta "se perde" (simula um timeout de leitura)."""

    def __init__(self, real: AsaasHttpGateway, *, drop_split: bool):
        self.real, self.drop_split, self.lost = real, drop_split, False
        self.name = real.name
        self.created: list[str] = []

    def create_customer(self, customer):
        return self.real.create_customer(customer)

    def find_charge(self, external_reference):
        return self.real.find_charge(external_reference)

    def create_charge(self, charge):
        if self.drop_split:
            charge = ChargeRequest(**{**charge.__dict__, "split": ()})
        result = self.real.create_charge(charge)
        self.created.append(result.external_id)
        if not self.lost:
            self.lost = True
            raise PaymentGatewayError("Resposta perdida (simulada).", retryable=True)
        return result


def main() -> int:  # noqa: PLR0915 — roteiro linear, mais legível em uma função
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--wallet-id", default="", help="walletId de outra conta do sandbox")
    parser.add_argument("--output", default="", help="arquivo JSON de evidência")
    args = parser.parse_args()

    api_key = settings.ASAAS_API_KEY
    if "sandbox" not in settings.ASAAS_API_URL or not api_key.startswith(SANDBOX_KEY_PREFIX):
        print("Recusado: use ASAAS_API_URL do sandbox e uma chave $aact_hmlg_ (ASAAS_API_KEY).")
        return 2

    real = gateway(api_key)
    report = Report()
    created_charges: list[str] = []
    state: dict = {}
    split = (SplitRule(args.wallet_id, Decimal("90.00")),) if args.wallet_id else ()
    reference = f"validacao-{uuid.uuid4()}"

    def invalid_key():
        try:
            gateway(SANDBOX_KEY_PREFIX + "invalida").find_charge("x")
        except PaymentGatewayError as exc:
            check(exc.status_code == HTTP_UNAUTHORIZED, exc.status_code)
            check(not exc.retryable, "not exc.retryable")
            return {"http_status": exc.status_code, "codes": list(exc.codes)}
        raise AssertionError("chave inválida foi aceita")

    def create_customer():
        cpf = valid_cpf(int(time.time()) % 900_000_000)
        state["customer"] = real.create_customer(
            CustomerData(
                name="Validação Lacrei",
                cpf=cpf,
                email=f"validacao+{uuid.uuid4().hex[:8]}@example.com",
                external_reference=reference,
            )
        )
        return {"customer_id": state["customer"], "cpf": f"***{cpf[3:9]}**"}

    def create_charge():
        result = real.create_charge(
            ChargeRequest(
                customer_id=state["customer"],
                billing_type="PIX",
                value=Decimal("10.00"),
                due_date=date.today() + timedelta(days=3),
                description="Validação da integração Lacrei",
                external_reference=reference,
                split=split,
            )
        )
        state["charge"] = result.external_id
        created_charges.append(result.external_id)
        return {"charge_id": result.external_id, "status": result.status, "split": bool(split)}

    def get_charge():
        result = real.get_charge(state["charge"])
        check(result.external_id == state["charge"], 'result.external_id == state["charge"]')
        return {"status": result.status}

    def find_by_reference():
        result = real.find_charge(reference)
        check(result is not None and result.external_id == state["charge"], result)
        return {"found": result.external_id}

    def validation_error():
        try:
            real.create_charge(
                ChargeRequest(
                    customer_id="cus_inexistente",
                    billing_type="PIX",
                    value=Decimal("10.00"),
                    due_date=date.today() + timedelta(days=3),
                    description="erro esperado",
                    external_reference=f"{reference}-erro",
                    split=(),
                )
            )
        except PaymentGatewayError as exc:
            check(exc.status_code == HTTP_BAD_REQUEST, f"esperado 400, veio {exc.status_code}")
            check(not exc.retryable, "not exc.retryable")
            return {"http_status": exc.status_code, "codes": list(exc.codes)}
        raise AssertionError("cobrança com cliente inexistente foi aceita")

    def end_to_end():
        professional = Professional.objects.create(
            social_name="Validação Lacrei",
            profession="Psicologia",
            address="Validação",
            contact=f"validacao+{uuid.uuid4().hex[:8]}@example.com",
            asaas_wallet_id=args.wallet_id or "sem-split",
        )
        patient = Patient.objects.create(
            social_name="Validação Lacrei",
            cpf=valid_cpf((int(time.time()) + 7) % 900_000_000),
            email=f"validacao+{uuid.uuid4().hex[:8]}@example.com",
        )
        appointment = Appointment.objects.create(
            professional=professional,
            patient=patient,
            date=timezone.now() + timedelta(days=3),
            price=Decimal("10.00"),
        )
        state["objects"] = (professional, patient, appointment)
        wrapped = LostResponseOnce(real, drop_split=not args.wallet_id)
        service = PaymentService(wrapped)
        try:
            service.charge_appointment(appointment.pk, billing_type="PIX")
            raise AssertionError("a primeira tentativa deveria ter falhado")
        except PaymentGatewayError:
            pass
        pending = Payment.objects.get(appointment=appointment)
        check(pending.status == "pending_gateway", f"{pending.status}: {pending.last_error}")
        outcome = service.charge_appointment(appointment.pk, billing_type="PIX")
        created_charges.extend(wrapped.created)
        at_gateway = real.find_charge(str(appointment.pk))
        check(outcome.payment.status == "awaiting_payment", outcome.payment.status)
        check(len(wrapped.created) == 1, wrapped.created)
        check(
            outcome.payment.external_id == at_gateway.external_id,
            "outcome.payment.external_id == at_gateway.external_id",
        )
        state["payment"] = outcome.payment
        return {
            "charges_created_at_gateway": len(wrapped.created),
            "attempts": outcome.payment.gateway_attempts,
            "status": outcome.payment.status,
            "split": bool(args.wallet_id),
        }

    def webhook():
        payment = state["payment"]
        token = "validacao-" + uuid.uuid4().hex + uuid.uuid4().hex
        body = {
            "id": f"evt_validacao_{uuid.uuid4().hex}",
            "event": "PAYMENT_RECEIVED",
            "payment": {
                "id": payment.external_id,
                "externalReference": str(payment.appointment_id),
            },
        }
        client = Client(HTTP_HOST="localhost")
        url = "/api/v1/webhooks/asaas/"
        with override_settings(ASAAS_WEBHOOK_TOKEN=token):
            wrong = client.post(
                url, body, content_type="application/json", HTTP_ASAAS_ACCESS_TOKEN=WRONG_TOKEN
            )
            right = client.post(
                url, body, content_type="application/json", HTTP_ASAAS_ACCESS_TOKEN=token
            )
            again = client.post(
                url, body, content_type="application/json", HTTP_ASAAS_ACCESS_TOKEN=token
            )
        payment.refresh_from_db()
        check(wrong.status_code == HTTP_UNAUTHORIZED, wrong.status_code)
        check(right.json() == {"result": "applied"}, right.content)
        check(again.json() == {"result": "duplicate"}, again.content)
        check(payment.status == "received", 'payment.status == "received"')
        return {"wrong_token": 401, "first": "applied", "repeated": "duplicate"}

    def cleanup():
        removed = 0
        for charge_id in dict.fromkeys(created_charges):
            response = real._client.delete(f"/payments/{charge_id}")
            removed += response.is_success
        professional, patient, appointment = state.get("objects", (None, None, None))
        if appointment is not None:
            WebhookEvent.objects.filter(external_payment_id__in=list(created_charges)).delete()
            Payment.objects.filter(appointment=appointment).delete()
            appointment.delete()
            patient.delete()
            professional.delete()
        return {"charges_removed_from_sandbox": removed}

    report.run("1. chave inválida → 401", invalid_key)
    if report.run("2. cria cliente", create_customer) and report.run(
        "3. cria cobrança", create_charge
    ):
        report.run("4. consulta cobrança por id", get_charge)
        report.run("5. busca por externalReference", find_by_reference)
    report.run("6. erro de validação → 400 não repetível", validation_error)
    if report.run("7. resposta perdida → retomada sem cobrança dupla", end_to_end):
        report.run("8. webhook: token, aplicação e duplicata", webhook)
    report.run("9. limpeza do sandbox e do banco local", cleanup)

    evidence = {
        "generated_at": timezone.now().isoformat(),
        "base_url": settings.ASAAS_API_URL,
        "split_tested": bool(args.wallet_id),
        "all_ok": all(step["ok"] for step in report.steps),
        "steps": report.steps,
    }
    if args.output:
        Path(args.output).write_text(json.dumps(evidence, indent=2, ensure_ascii=False) + "\n")
        print(f"Evidência gravada em {args.output}")
    return 0 if evidence["all_ok"] else 1


if __name__ == "__main__":
    sys.exit(main())

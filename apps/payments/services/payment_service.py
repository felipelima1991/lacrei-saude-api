"""Regras de negócio de cobrança e split. Não conhece HTTP nem o formato da API do Asaas."""

import logging
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.appointments.models import Appointment
from apps.patients.models import Patient
from apps.payments.models import Payment, WebhookEvent
from apps.payments.services.asaas_service import (
    ChargeRequest,
    ChargeResult,
    CustomerData,
    PaymentGateway,
    PaymentGatewayError,
    SplitRule,
)

logger = logging.getLogger(__name__)

HUNDRED = Decimal("100")
CENTS = Decimal("0.01")


class ChargeNotAllowedError(Exception):
    def __init__(self, message: str, code: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class SplitBreakdown:
    """Divisão estimada sobre o valor bruto.

    O Asaas desconta a própria tarifa antes de aplicar o percentual do split, então os
    valores líquidos reais são um pouco menores — por isso "estimated".
    """

    platform_fee_percent: Decimal
    professional_percent: Decimal
    estimated_professional_amount: Decimal
    estimated_platform_amount: Decimal


def calculate_split(value: Decimal, platform_fee_percent: Decimal) -> SplitBreakdown:
    if not Decimal("0") <= platform_fee_percent < HUNDRED:
        raise ValueError("A taxa da plataforma deve estar entre 0 e 100 (exclusivo).")
    professional_percent = HUNDRED - platform_fee_percent
    professional_amount = (value * professional_percent / HUNDRED).quantize(
        CENTS, rounding=ROUND_HALF_UP
    )
    return SplitBreakdown(
        platform_fee_percent=platform_fee_percent,
        professional_percent=professional_percent,
        estimated_professional_amount=professional_amount,
        # Subtração (e não outro cálculo) garante que as partes somam exatamente o total.
        estimated_platform_amount=value - professional_amount,
    )


@dataclass(frozen=True)
class ChargeOutcome:
    payment: Payment
    created: bool  # esta chamada registrou a cobrança no provedor
    in_progress: bool = False  # outra requisição está registrando agora


@dataclass(frozen=True)
class _Claim:
    payment: Payment
    attempt: int = 0
    resume: bool = False  # a tentativa anterior pode ter criado a cobrança no provedor
    settled: bool = False  # nada a fazer: devolver o estado atual
    in_progress: bool = False


def _lease() -> timedelta:
    return timedelta(seconds=settings.PAYMENT_GATEWAY_LEASE_SECONDS)


class PaymentService:
    """Cobrança com split, sem transação de banco aberta durante chamadas HTTP.

    Cada cobrança passa por três passos:
    1. `_claim` (transação curta): trava a consulta, valida e grava a cobrança local em
       PENDING_GATEWAY com uma tentativa numerada e um lease. Commit.
    2. `_register_at_gateway` (SEM transação): fala com o provedor. Se for uma retomada,
       primeiro procura a cobrança pelo externalReference (o id da consulta).
    3. `_record_success` / `_record_failure` (transação curta): grava o resultado, mas só
       se a tentativa ainda for a vigente.

    Assim nenhuma conexão fica presa esperando o provedor, um timeout não apaga a
    evidência de que a cobrança pode existir, e a retomada não cobra duas vezes.
    """

    def __init__(self, gateway: PaymentGateway):
        self.gateway = gateway

    # ---- API pública -------------------------------------------------------------------
    def charge_appointment(
        self, appointment_id, *, billing_type: str, due_date: date | None = None
    ) -> ChargeOutcome:
        """Cria (ou devolve a existente) a cobrança com split de uma consulta. Idempotente."""
        claim = self._claim(appointment_id, billing_type=billing_type, due_date=due_date)
        if claim.settled:
            return ChargeOutcome(claim.payment, created=False, in_progress=claim.in_progress)

        try:
            result = self._register_at_gateway(claim.payment, resume=claim.resume)
        except PaymentGatewayError as exc:
            self._record_failure(claim.payment.pk, claim.attempt, exc)
            raise
        payment = self._record_success(claim.payment.pk, claim.attempt, result)
        return ChargeOutcome(payment, created=True)

    def reconcile_pending(self, *, older_than: timedelta) -> Counter:
        """Resolve cobranças presas em PENDING_GATEWAY (timeout, processo morto no meio).

        Procura cada uma no provedor pelo externalReference: achou, vira AWAITING_PAYMENT;
        não achou, vira FAILED (e pode ser cobrada de novo). Nunca cria cobrança: criar é
        decisão de quem pediu a cobrança, não de um job.
        """
        outcome: Counter = Counter()
        cutoff = timezone.now() - older_than
        candidates = Payment.objects.filter(
            status=Payment.Status.PENDING_GATEWAY, updated_at__lt=cutoff
        ).values_list("pk", flat=True)
        for payment_id in list(candidates):
            claim = self._claim_for_reconcile(payment_id)
            if claim is None:
                outcome["skipped"] += 1
                continue
            try:
                found = self.gateway.find_charge(str(claim.payment.appointment_id))
            except PaymentGatewayError as exc:
                self._record_failure(payment_id, claim.attempt, exc)
                outcome["gateway_error"] += 1
                continue
            if found is None:
                self._mark_failed(payment_id, claim.attempt, "not_found_at_gateway")
                outcome["failed"] += 1
            else:
                self._record_success(payment_id, claim.attempt, found)
                outcome["recovered"] += 1
        return outcome

    # ---- Passo 1: reserva (transação curta) ----------------------------------------------
    def _claim(self, appointment_id, *, billing_type: str, due_date: date | None) -> _Claim:
        with transaction.atomic():
            # Lock na consulta só durante esta transação curta (milissegundos), para que
            # duas requisições simultâneas não criem duas cobranças locais.
            appointment = (
                Appointment.objects.select_for_update()
                .select_related("professional", "patient")
                .get(pk=appointment_id)
            )
            payment = Payment.objects.filter(appointment=appointment).first()
            now = timezone.now()
            pending = Payment.Status.PENDING_GATEWAY

            if payment is not None and payment.status not in {pending, Payment.Status.FAILED}:
                return _Claim(payment, settled=True)
            if (
                payment is not None
                and payment.status == pending
                and payment.gateway_lease_until is not None
                and payment.gateway_lease_until > now
            ):
                return _Claim(payment, settled=True, in_progress=True)

            resume = payment is not None and payment.status == pending
            if not resume:
                # Cobrança nova, ou nova tentativa depois de FAILED (o provedor não tem
                # nenhuma cobrança dela): valida e tira um snapshot atualizado.
                self._ensure_chargeable(appointment)
                due = due_date or timezone.localdate()
                if due < timezone.localdate():
                    raise ChargeNotAllowedError(
                        "O vencimento não pode estar no passado.", "invalid_due_date"
                    )
                payment = self._snapshot(payment, appointment, billing_type, due)

            payment.status = pending
            payment.gateway_attempts += 1
            payment.gateway_lease_until = now + _lease()
            payment.last_error = ""
            payment.save()
        return _Claim(payment, attempt=payment.gateway_attempts, resume=resume)

    def _snapshot(
        self, payment: Payment | None, appointment: Appointment, billing_type: str, due: date
    ) -> Payment:
        fee = Decimal(str(settings.ASAAS_PLATFORM_FEE_PERCENT))
        split = calculate_split(appointment.price, fee)
        payment = payment or Payment(appointment=appointment)
        payment.gateway = self.gateway.name
        payment.billing_type = billing_type
        payment.value = appointment.price
        payment.due_date = due
        payment.platform_fee_percent = split.platform_fee_percent
        payment.professional_split_percent = split.professional_percent
        payment.professional_wallet_id = appointment.professional.asaas_wallet_id
        return payment

    def _claim_for_reconcile(self, payment_id) -> _Claim | None:
        with transaction.atomic():
            payment = (
                Payment.objects.select_for_update(skip_locked=True)
                .filter(pk=payment_id, status=Payment.Status.PENDING_GATEWAY)
                .first()
            )
            now = timezone.now()
            if payment is None or (
                payment.gateway_lease_until is not None and payment.gateway_lease_until > now
            ):
                return None
            payment.gateway_attempts += 1
            payment.gateway_lease_until = now + _lease()
            payment.save(update_fields=["gateway_attempts", "gateway_lease_until", "updated_at"])
        return _Claim(payment, attempt=payment.gateway_attempts, resume=True)

    # ---- Passo 2: provedor (sem transação) -----------------------------------------------
    def _register_at_gateway(self, payment: Payment, *, resume: bool) -> ChargeResult:
        appointment = Appointment.objects.select_related("professional", "patient").get(
            pk=payment.appointment_id
        )
        if resume:
            found = self.gateway.find_charge(str(appointment.pk))
            if found is not None:
                logger.info("payment_recovered", extra={"payment_id": str(payment.pk)})
                return found

        return self.gateway.create_charge(
            ChargeRequest(
                customer_id=self._ensure_customer(appointment.patient),
                billing_type=payment.billing_type,
                value=payment.value,
                due_date=payment.due_date,
                description=f"Consulta {appointment.professional.profession}",
                external_reference=str(appointment.pk),
                split=(
                    SplitRule(
                        wallet_id=payment.professional_wallet_id,
                        percent=payment.professional_split_percent,
                    ),
                ),
            )
        )

    def _ensure_customer(self, patient: Patient) -> str:
        if patient.asaas_customer_id:
            return patient.asaas_customer_id
        customer_id = self.gateway.create_customer(
            CustomerData(
                name=patient.social_name,
                cpf=patient.cpf,
                email=patient.email,
                external_reference=str(patient.pk),
            )
        )
        # UPDATE condicional (atômico por si só): se outra cobrança do mesmo paciente
        # gravou um cliente antes, fica o dela.
        claimed = Patient.objects.filter(pk=patient.pk, asaas_customer_id="").update(
            asaas_customer_id=customer_id, updated_at=timezone.now()
        )
        if not claimed:
            logger.warning("asaas_customer_race", extra={"patient_id": str(patient.pk)})
            patient.refresh_from_db(fields=["asaas_customer_id"])
            return patient.asaas_customer_id
        return customer_id

    # ---- Passo 3: resultado (transação curta) --------------------------------------------
    def _record_success(self, payment_id, attempt: int, result: ChargeResult) -> Payment:
        with transaction.atomic():
            payment = Payment.objects.select_for_update().get(pk=payment_id)
            if payment.external_id and payment.external_id != result.external_id:
                # Duas cobranças no provedor para a mesma consulta: só acontece se uma
                # tentativa passar do lease. Mantém a primeira e pede ação manual.
                logger.error(
                    "payment_duplicate_at_gateway",
                    extra={"payment_id": str(payment.pk), "attempt": attempt},
                )
            else:
                payment.external_id = result.external_id
                payment.invoice_url = result.invoice_url
            if payment.status in {Payment.Status.PENDING_GATEWAY, Payment.Status.FAILED}:
                payment.status = Payment.Status.AWAITING_PAYMENT
            if payment.gateway_attempts == attempt:
                payment.gateway_lease_until = None
            payment.last_error = ""
            payment.save()
        logger.info(
            "payment_registered",
            extra={"payment_id": str(payment.pk), "gateway": payment.gateway, "attempt": attempt},
        )
        return payment

    def _record_failure(self, payment_id, attempt: int, exc: PaymentGatewayError) -> None:
        reason = ",".join(exc.codes) or ("gateway_unavailable" if exc.retryable else "rejected")
        if exc.retryable:
            # Ambíguo (timeout/5xx): a cobrança pode existir. Continua PENDING_GATEWAY,
            # com o lease liberado: a próxima tentativa (ou o reconcile) procura antes.
            self._release(payment_id, attempt, reason)
        else:
            self._mark_failed(payment_id, attempt, reason)

    def _release(self, payment_id, attempt: int, reason: str) -> None:
        Payment.objects.filter(
            pk=payment_id, gateway_attempts=attempt, status=Payment.Status.PENDING_GATEWAY
        ).update(gateway_lease_until=None, last_error=reason[:200], updated_at=timezone.now())

    def _mark_failed(self, payment_id, attempt: int, reason: str) -> None:
        # O provedor recusou: nenhuma cobrança foi criada, então pode ser tentada de novo.
        Payment.objects.filter(
            pk=payment_id, gateway_attempts=attempt, status=Payment.Status.PENDING_GATEWAY
        ).update(
            status=Payment.Status.FAILED,
            gateway_lease_until=None,
            last_error=reason[:200],
            updated_at=timezone.now(),
        )
        logger.warning("payment_failed", extra={"payment_id": str(payment_id), "reason": reason})

    @staticmethod
    def _ensure_chargeable(appointment: Appointment) -> None:
        if appointment.status != Appointment.Status.SCHEDULED:
            raise ChargeNotAllowedError(
                "Só consultas agendadas podem ser cobradas.", "appointment_not_scheduled"
            )
        if appointment.price <= 0:
            raise ChargeNotAllowedError("Consulta gratuita não gera cobrança.", "free_appointment")
        if not appointment.professional.asaas_wallet_id:
            raise ChargeNotAllowedError(
                "O profissional não tem carteira Asaas cadastrada para receber o split.",
                "professional_without_wallet",
            )


# --------------------------------------------------------------------------
# Webhook
# --------------------------------------------------------------------------
# [Provável] nomes de eventos de cobrança da API v3 do Asaas.
EVENT_STATUS = {
    "PAYMENT_CONFIRMED": Payment.Status.CONFIRMED,
    "PAYMENT_RECEIVED": Payment.Status.RECEIVED,
    "PAYMENT_OVERDUE": Payment.Status.OVERDUE,
    "PAYMENT_REFUNDED": Payment.Status.REFUNDED,
    "PAYMENT_DELETED": Payment.Status.CANCELLED,
}
# Webhooks podem chegar fora de ordem: o status só avança, nunca regride
# (ex.: um OVERDUE atrasado não desfaz um RECEIVED).
_STATUS_RANK = {
    Payment.Status.PENDING_GATEWAY: 0,
    Payment.Status.AWAITING_PAYMENT: 0,
    Payment.Status.FAILED: 0,
    Payment.Status.OVERDUE: 1,
    Payment.Status.CONFIRMED: 2,
    Payment.Status.RECEIVED: 3,
    Payment.Status.REFUNDED: 4,
    Payment.Status.CANCELLED: 4,
}


def _find_payment_for_update(external_id: str, external_reference: str) -> Payment | None:
    payment = Payment.objects.select_for_update().filter(external_id=external_id).first()
    if payment is not None or not external_reference:
        return payment
    # O webhook pode chegar antes de gravarmos a resposta do provedor (a cobrança foi
    # criada, mas o passo 3 ainda não rodou, ou houve timeout). O externalReference é o id
    # da consulta: liga o evento à cobrança local que ainda não tem external_id.
    try:
        appointment_id = uuid.UUID(external_reference)
    except ValueError:
        return None
    payment = (
        Payment.objects.select_for_update()
        .filter(appointment_id=appointment_id, external_id__isnull=True)
        .first()
    )
    if payment is not None:
        payment.external_id = external_id
    return payment


def handle_webhook_event(payload: dict) -> str:
    """Processa um evento do Asaas. Retorna o desfecho (para log e resposta)."""
    event_type = str(payload.get("event", ""))
    payment_data = payload.get("payment") or {}
    external_id = str(payment_data.get("id", ""))
    external_reference = str(payment_data.get("externalReference") or "")
    # Sem id de evento, deduplica por (tipo, cobrança): o mesmo fato não é aplicado 2x.
    event_id = str(payload.get("id") or f"{event_type}:{external_id}")

    new_status = EVENT_STATUS.get(event_type)
    if new_status is None or not external_id:
        return "ignored"

    with transaction.atomic():
        payment = _find_payment_for_update(external_id, external_reference)
        if payment is None:
            # Não registra o evento como processado: uma reentrega futura ainda pode
            # aplicá-lo (e o reconcile_payments cobre o caso de nunca chegar).
            return "unknown_payment"

        _, created = WebhookEvent.objects.get_or_create(
            event_id=event_id,
            defaults={"event_type": event_type, "external_payment_id": external_id},
        )
        if not created:
            return "duplicate"
        if _STATUS_RANK[new_status] < _STATUS_RANK[Payment.Status(payment.status)]:
            payment.save(update_fields=["external_id", "updated_at"])
            return "stale"
        payment.status = new_status
        payment.gateway_lease_until = None
        payment.save(update_fields=["status", "external_id", "gateway_lease_until", "updated_at"])
    return "applied"

"""Regras de negócio de cobrança e split. Não conhece HTTP nem o formato da API do Asaas."""

import logging
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.appointments.models import Appointment
from apps.payments.models import Payment, WebhookEvent
from apps.payments.services.asaas_service import (
    ChargeRequest,
    CustomerData,
    PaymentGateway,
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


class PaymentService:
    def __init__(self, gateway: PaymentGateway):
        self.gateway = gateway

    def charge_appointment(
        self, appointment_id, *, billing_type: str, due_date: date | None = None
    ) -> tuple[Payment, bool]:
        """Cria (ou devolve a existente) a cobrança com split de uma consulta.

        Retorna (payment, created). Idempotente: chamar duas vezes não cobra duas vezes.
        """
        with transaction.atomic():
            # Lock na linha da consulta: duas requisições simultâneas não geram duas
            # cobranças no provedor (a segunda espera e encontra a primeira pronta).
            appointment = (
                Appointment.objects.select_for_update()
                .select_related("professional", "patient")
                .get(pk=appointment_id)
            )
            existing = Payment.objects.filter(appointment=appointment).first()
            if existing is not None:
                return existing, False

            self._ensure_chargeable(appointment)
            due = due_date or timezone.localdate()
            if due < timezone.localdate():
                raise ChargeNotAllowedError(
                    "O vencimento não pode estar no passado.", "invalid_due_date"
                )

            fee = Decimal(str(settings.ASAAS_PLATFORM_FEE_PERCENT))
            split = calculate_split(appointment.price, fee)
            customer_id = self._ensure_customer(appointment)

            result = self.gateway.create_charge(
                ChargeRequest(
                    customer_id=customer_id,
                    billing_type=billing_type,
                    value=appointment.price,
                    due_date=due,
                    description=f"Consulta {appointment.professional.profession}",
                    external_reference=str(appointment.pk),
                    split=(
                        SplitRule(
                            wallet_id=appointment.professional.asaas_wallet_id,
                            percent=split.professional_percent,
                        ),
                    ),
                )
            )
            payment = Payment.objects.create(
                appointment=appointment,
                gateway=self.gateway.name,
                external_id=result.external_id,
                billing_type=billing_type,
                value=appointment.price,
                due_date=due,
                invoice_url=result.invoice_url,
                platform_fee_percent=split.platform_fee_percent,
                professional_split_percent=split.professional_percent,
                professional_wallet_id=appointment.professional.asaas_wallet_id,
            )
        logger.info(
            "payment_created",
            extra={
                "payment_id": str(payment.pk),
                "appointment_id": str(appointment.pk),
                "gateway": self.gateway.name,
            },
        )
        return payment, True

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

    def _ensure_customer(self, appointment: Appointment) -> str:
        patient = appointment.patient
        if not patient.asaas_customer_id:
            patient.asaas_customer_id = self.gateway.create_customer(
                CustomerData(
                    name=patient.social_name,
                    cpf=patient.cpf,
                    email=patient.email,
                    external_reference=str(patient.pk),
                )
            )
            patient.save(update_fields=["asaas_customer_id", "updated_at"])
        return patient.asaas_customer_id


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
    Payment.Status.PENDING: 0,
    Payment.Status.OVERDUE: 1,
    Payment.Status.CONFIRMED: 2,
    Payment.Status.RECEIVED: 3,
    Payment.Status.REFUNDED: 4,
    Payment.Status.CANCELLED: 4,
}


def handle_webhook_event(payload: dict) -> str:
    """Processa um evento do Asaas. Retorna o desfecho (para log e resposta)."""
    event_type = str(payload.get("event", ""))
    payment_data = payload.get("payment") or {}
    external_id = str(payment_data.get("id", ""))
    # Sem id de evento, deduplica por (tipo, cobrança): o mesmo fato não é aplicado 2x.
    event_id = str(payload.get("id") or f"{event_type}:{external_id}")

    new_status = EVENT_STATUS.get(event_type)
    if new_status is None or not external_id:
        return "ignored"

    with transaction.atomic():
        _, created = WebhookEvent.objects.get_or_create(
            event_id=event_id,
            defaults={"event_type": event_type, "external_payment_id": external_id},
        )
        if not created:
            return "duplicate"

        payment = Payment.objects.select_for_update().filter(external_id=external_id).first()
        if payment is None:
            return "unknown_payment"
        if _STATUS_RANK[new_status] < _STATUS_RANK[Payment.Status(payment.status)]:
            return "stale"
        payment.status = new_status
        payment.save(update_fields=["status", "updated_at"])
    return "applied"

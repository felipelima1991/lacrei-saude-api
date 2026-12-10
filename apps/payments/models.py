from django.db import models

from apps.appointments.models import Appointment
from apps.core.models import BaseModel
from apps.core.permissions import is_admin


class PaymentQuerySet(models.QuerySet):
    def visible_to(self, user) -> "PaymentQuerySet":
        """Mesmo escopo das consultas: só as partes da consulta (e o admin) veem a cobrança."""
        if is_admin(user):
            return self.all()
        if not (user and user.is_authenticated):
            return self.none()
        return self.filter(
            models.Q(appointment__patient__user=user)
            | models.Q(appointment__professional__user=user)
        )


class Payment(BaseModel):
    """Cobrança de uma consulta, espelho local da cobrança no Asaas.

    Máquina de estados (a chamada HTTP ao provedor acontece FORA de transação):

        PENDING_GATEWAY ──(provedor criou)──> AWAITING_PAYMENT ──(webhook)──> CONFIRMED,
              │   ▲                                                         RECEIVED, ...
              │   └─(timeout/5xx: segue pendente; a próxima tentativa ou o
              │      `reconcile_payments` procura a cobrança por externalReference)
              └──(provedor recusou, ou a reconciliação não a encontrou)──> FAILED
                                                    FAILED ──(nova tentativa)──> PENDING_GATEWAY
    """

    class Status(models.TextChoices):
        PENDING_GATEWAY = "pending_gateway", "Registrando no provedor"
        AWAITING_PAYMENT = "awaiting_payment", "Aguardando pagamento"
        CONFIRMED = "confirmed", "Confirmado"
        RECEIVED = "received", "Recebido"
        OVERDUE = "overdue", "Vencido"
        REFUNDED = "refunded", "Estornado"
        CANCELLED = "cancelled", "Cancelado"
        FAILED = "failed", "Falhou no provedor"

    class BillingType(models.TextChoices):
        PIX = "PIX", "Pix"
        BOLETO = "BOLETO", "Boleto"
        CREDIT_CARD = "CREDIT_CARD", "Cartão de crédito"
        UNDEFINED = "UNDEFINED", "Pessoa paga escolhe"

    # OneToOne: no máximo UMA cobrança por consulta (idempotência garantida pelo banco).
    appointment = models.OneToOneField(
        Appointment, on_delete=models.PROTECT, related_name="payment"
    )
    gateway = models.CharField(max_length=20)  # "asaas" | "mock"
    # Nulo enquanto o provedor não confirmou a criação (PENDING_GATEWAY / FAILED).
    external_id = models.CharField(max_length=64, unique=True, null=True, blank=True)
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.PENDING_GATEWAY, db_index=True
    )
    billing_type = models.CharField(max_length=20, choices=BillingType.choices)
    value = models.DecimalField(max_digits=10, decimal_places=2)
    due_date = models.DateField()
    invoice_url = models.URLField(blank=True, default="")
    # Snapshot do split no momento da cobrança: mudar a taxa depois não reescreve o passado.
    platform_fee_percent = models.DecimalField(max_digits=5, decimal_places=2)
    professional_split_percent = models.DecimalField(max_digits=5, decimal_places=2)
    professional_wallet_id = models.CharField(max_length=64)
    # Controle da chamada ao provedor (sem lock de banco durante o HTTP):
    # - attempts: cada tentativa ganha um número; só ela pode gravar o próprio resultado.
    # - lease_until: enquanto no futuro, outra requisição não inicia uma tentativa paralela.
    gateway_attempts = models.PositiveSmallIntegerField(default=0)
    gateway_lease_until = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=200, blank=True, default="")

    objects = PaymentQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "pagamento"
        verbose_name_plural = "pagamentos"

    def __str__(self) -> str:
        return f"{self.external_id} ({self.status})"


class WebhookEvent(BaseModel):
    """Eventos já processados: o Asaas reenvia em caso de falha, então o handler é idempotente."""

    event_id = models.CharField(max_length=100, unique=True)
    event_type = models.CharField(max_length=60)
    external_payment_id = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.event_type} {self.event_id}"

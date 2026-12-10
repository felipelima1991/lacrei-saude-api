from decimal import Decimal

from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q

from apps.core.models import BaseModel
from apps.core.permissions import is_admin
from apps.patients.models import Patient
from apps.professionals.models import Professional


class AppointmentQuerySet(models.QuerySet):
    def visible_to(self, user) -> "AppointmentQuerySet":
        """Escopo: admin vê todas; os demais só as consultas em que são parte."""
        if is_admin(user):
            return self.all()
        if not (user and user.is_authenticated):
            return self.none()
        return self.filter(Q(patient__user=user) | Q(professional__user=user))


class Appointment(BaseModel):
    class Status(models.TextChoices):
        SCHEDULED = "scheduled", "Agendada"
        COMPLETED = "completed", "Realizada"
        CANCELLED = "cancelled", "Cancelada"

    date = models.DateTimeField("data e hora", db_index=True)
    # PROTECT: consulta é registro histórico (clínico e financeiro). Apagar um profissional
    # não pode apagar em cascata o histórico — a API responde 409 e exige tratar as
    # consultas antes. CASCADE aqui seria perda silenciosa de dados.
    professional = models.ForeignKey(
        Professional,
        on_delete=models.PROTECT,
        related_name="appointments",
        verbose_name="profissional",
    )
    # PROTECT pelo mesmo motivo: o histórico de atendimento do paciente não some em cascata.
    patient = models.ForeignKey(
        Patient,
        on_delete=models.PROTECT,
        related_name="appointments",
        verbose_name="paciente",
    )
    # Decimal, nunca float, para dinheiro. 0 = consulta gratuita (não gera cobrança).
    price = models.DecimalField(
        "valor (R$)",
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.SCHEDULED, db_index=True
    )
    # Dado pessoal sensível de saúde (LGPD art. 5º, II): nunca logado, omitido em listagens.
    notes = models.TextField("observações", blank=True, default="", max_length=2000)

    objects = AppointmentQuerySet.as_manager()

    class Meta:
        ordering = ["date"]
        verbose_name = "consulta"
        verbose_name_plural = "consultas"
        indexes = [models.Index(fields=["professional", "date"])]
        constraints = [
            # Garantia no banco (não só na aplicação) contra agendamento duplo, inclusive
            # sob concorrência. Consultas canceladas liberam o horário.
            models.UniqueConstraint(
                fields=["professional", "date"],
                condition=Q(status="scheduled"),
                name="unique_scheduled_slot_per_professional",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.professional.social_name} @ {self.date:%Y-%m-%d %H:%M}"

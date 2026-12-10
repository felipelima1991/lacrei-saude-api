from django.conf import settings
from django.db import models

from apps.core.models import BaseModel
from apps.core.permissions import is_admin
from apps.patients.validators import mask_cpf


class PatientQuerySet(models.QuerySet):
    def visible_to(self, user) -> "PatientQuerySet":
        """Escopo de leitura: admin vê todos; o paciente vê a si; o profissional vê quem
        tem (ou teve) consulta com ele."""
        if is_admin(user):
            return self.all()
        if not (user and user.is_authenticated):
            return self.none()
        return self.filter(
            models.Q(user=user) | models.Q(appointments__professional__user=user)
        ).distinct()


class Patient(BaseModel):
    """Pessoa atendida. Cadastro mínimo: só o necessário para agendar e cobrar.

    `cpf` é exigido pelo Asaas para emitir cobrança. É tratado como dado restrito:
    write-only na API (respostas trazem apenas `cpf_masked`), nunca logado, nunca
    usado como filtro em query string (que acaba em logs de ALB/CDN).
    """

    social_name = models.CharField("nome social", max_length=150, db_index=True)
    cpf = models.CharField("CPF", max_length=11, unique=True)
    email = models.EmailField("e-mail", max_length=254)
    # Conta de acesso do paciente: ele vê e edita só o próprio cadastro e as próprias consultas.
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="patient_profile",
        verbose_name="usuário",
    )
    # Preenchido na primeira cobrança: evita recriar o cliente no Asaas a cada consulta.
    asaas_customer_id = models.CharField(max_length=64, blank=True, default="", editable=False)

    objects = PatientQuerySet.as_manager()

    class Meta:
        ordering = ["social_name"]
        verbose_name = "paciente"
        verbose_name_plural = "pacientes"

    def __str__(self) -> str:
        return self.social_name

    @property
    def cpf_masked(self) -> str:
        return mask_cpf(self.cpf)

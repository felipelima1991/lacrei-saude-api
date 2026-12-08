from django.db import models

from apps.core.models import BaseModel
from apps.patients.validators import mask_cpf


class Patient(BaseModel):
    """Pessoa atendida. Cadastro mínimo: só o necessário para agendar e cobrar.

    `cpf` é exigido pelo Asaas para emitir cobrança. É tratado como dado restrito:
    write-only na API (respostas trazem apenas `cpf_masked`), nunca logado, nunca
    usado como filtro em query string (que acaba em logs de ALB/CDN).
    """

    social_name = models.CharField("nome social", max_length=150, db_index=True)
    cpf = models.CharField("CPF", max_length=11, unique=True)
    email = models.EmailField("e-mail", max_length=254)
    # Preenchido na primeira cobrança: evita recriar o cliente no Asaas a cada consulta.
    asaas_customer_id = models.CharField(max_length=64, blank=True, default="", editable=False)

    class Meta:
        ordering = ["social_name"]
        verbose_name = "paciente"
        verbose_name_plural = "pacientes"

    def __str__(self) -> str:
        return self.social_name

    @property
    def cpf_masked(self) -> str:
        return mask_cpf(self.cpf)

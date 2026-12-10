from django.conf import settings
from django.db import models

from apps.core.crypto import blind_index, decrypt, encrypt
from apps.core.models import BaseModel
from apps.core.permissions import is_admin
from apps.patients.validators import mask_cpf

# Separa o domínio do HMAC: o mesmo CPF em outro campo/tabela geraria outro índice.
CPF_INDEX_PURPOSE = "patient.cpf"


def cpf_index(cpf: str) -> str:
    """Blind index de um CPF já normalizado (11 dígitos)."""
    return blind_index(cpf, purpose=CPF_INDEX_PURPOSE)


class PatientQuerySet(models.QuerySet):
    def with_cpf(self, cpf: str) -> "PatientQuerySet":
        """Busca exata por CPF normalizado, via blind index (o banco nunca vê o CPF)."""
        return self.filter(cpf_hash=cpf_index(cpf))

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

    O CPF (exigido pelo Asaas para cobrar) nunca é gravado em texto puro:
    - `cpf_encrypted`: Fernet com chave fora do banco; só a aplicação lê de volta.
    - `cpf_hash`: blind index HMAC-SHA256, com `UNIQUE`, para unicidade e busca exata.
    Na API ele é write-only (respostas trazem só `cpf_masked`), nunca é logado e nunca
    vira filtro em query string (que acaba em logs de ALB/CDN).
    """

    social_name = models.CharField("nome social", max_length=150, db_index=True)
    cpf_encrypted = models.TextField("CPF (cifrado)", editable=False)
    cpf_hash = models.CharField("índice cego do CPF", max_length=64, unique=True, editable=False)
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
    def cpf(self) -> str:
        """CPF em claro, decifrado sob demanda (só em memória, nunca persistido assim)."""
        return decrypt(self.cpf_encrypted) if self.cpf_encrypted else ""

    @cpf.setter
    def cpf(self, value: str) -> None:
        self.cpf_encrypted = encrypt(value)
        self.cpf_hash = cpf_index(value)

    @property
    def cpf_masked(self) -> str:
        return mask_cpf(self.cpf)

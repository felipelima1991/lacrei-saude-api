from django.conf import settings
from django.db import models

from apps.core.models import BaseModel


class Professional(BaseModel):
    """Profissional da saúde.

    `social_name` é o identificador principal em toda a API: é o nome pelo qual a pessoa
    escolhe ser chamada. Não existe campo de "nome civil" porque o domínio não precisa
    dele — dado que não é coletado não pode vazar (minimização, LGPD art. 6º, III).
    """

    social_name = models.CharField("nome social", max_length=150, db_index=True)
    profession = models.CharField("profissão / especialidade", max_length=100, db_index=True)
    address = models.CharField("endereço completo", max_length=255)
    contact = models.CharField(
        "contato",
        max_length=254,
        unique=True,
        help_text="E-mail ou telefone brasileiro, armazenado normalizado.",
    )
    # Conta de acesso da pessoa profissional: base da autorização por objeto (ela edita o
    # próprio cadastro e vê só as próprias consultas). Nulo = cadastro sem login.
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="professional_profile",
        verbose_name="usuário",
    )
    # Carteira do profissional no Asaas: destino do split. Vazio = ainda não pode receber.
    asaas_wallet_id = models.CharField("wallet ID no Asaas", max_length=64, blank=True, default="")

    class Meta:
        ordering = ["social_name"]
        verbose_name = "profissional"
        verbose_name_plural = "profissionais"

    def __str__(self) -> str:
        return f"{self.social_name} ({self.profession})"

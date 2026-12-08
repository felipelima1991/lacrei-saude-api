import uuid

from django.db import models


class BaseModel(models.Model):
    """Base de todas as entidades do domínio.

    - `id` UUID v4: impede enumeração de registros (IDOR) e permite gerar IDs fora do banco,
      útil para integrações distribuídas (ex.: `externalReference` no Asaas).
    - `created_at` / `updated_at`: trilha mínima de auditoria.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True

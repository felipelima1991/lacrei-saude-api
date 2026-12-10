# MIGRATION_PHASE: contract — incompatível com o código anterior. Ver docs/ROLLBACK_STRATEGY.md.
"""Proteção do CPF, fase 3 de 3 (CONTRACT): remove o CPF em texto puro.

Em produção, esta migration vai numa versão POSTERIOR à que já lê e grava só as colunas
novas (veja docs/ROLLBACK_STRATEGY.md). Depois dela, voltar a imagem para uma versão que
lê `cpf` deixa de ser possível sem restaurar o backup: por isso ela é separada das fases 1
e 2. O reverse recria a coluna, e o reverse da fase 2 a repopula a partir do valor cifrado.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("patients", "0004_cpf_protection_backfill")]

    operations = [
        migrations.RemoveField(model_name="patient", name="cpf"),
        migrations.AlterField(
            model_name="patient",
            name="cpf_encrypted",
            field=models.TextField(editable=False, verbose_name="CPF (cifrado)"),
        ),
        migrations.AlterField(
            model_name="patient",
            name="cpf_hash",
            field=models.CharField(
                editable=False, max_length=64, unique=True, verbose_name="índice cego do CPF"
            ),
        ),
    ]

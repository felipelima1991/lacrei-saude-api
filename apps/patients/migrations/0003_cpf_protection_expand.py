"""Proteção do CPF, fase 1 de 3 (EXPAND): adiciona as colunas novas, nulas.

Compatível com a versão anterior do código: ela continua lendo e gravando só `cpf`, e as
colunas novas, nulas, não a afetam. Pode ser aplicada antes do deploy do código novo.

`cpf` passa a aceitar nulo (o código antigo sempre o preenche, então nada muda para ele):
é o que permite à fase 3 ser revertida, recriando a coluna numa tabela com linhas.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("patients", "0002_user_profile_link")]

    operations = [
        migrations.AlterField(
            model_name="patient",
            name="cpf",
            field=models.CharField(max_length=11, null=True, unique=True, verbose_name="CPF"),
        ),
        migrations.AddField(
            model_name="patient",
            name="cpf_encrypted",
            field=models.TextField(editable=False, null=True, verbose_name="CPF (cifrado)"),
        ),
        migrations.AddField(
            model_name="patient",
            name="cpf_hash",
            field=models.CharField(
                editable=False,
                max_length=64,
                null=True,
                unique=True,
                verbose_name="índice cego do CPF",
            ),
        ),
    ]

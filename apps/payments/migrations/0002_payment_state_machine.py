# MIGRATION_PHASE: contract — incompatível com o código anterior. Ver docs/ROLLBACK_STRATEGY.md.
"""Máquina de estados da cobrança: a chamada ao provedor sai de dentro da transação.

- `external_id` passa a aceitar nulo (a linha local nasce antes da cobrança no provedor).
- Novos campos de controle da tentativa (`gateway_attempts`, `gateway_lease_until`,
  `last_error`).
- `pending` vira `awaiting_payment`; surgem `pending_gateway` e `failed`.

Reversível enquanto nenhuma cobrança estiver em `pending_gateway` ou `failed`: esses
estados não existem no esquema anterior (e lá `external_id` é obrigatório). Nesse caso o
reverse para com uma mensagem, em vez de apagar ou inventar dados.
"""

from django.db import migrations, models


def forwards(apps, schema_editor):
    Payment = apps.get_model("payments", "Payment")
    Payment.objects.filter(status="pending").update(status="awaiting_payment")


def backwards(apps, schema_editor):
    Payment = apps.get_model("payments", "Payment")
    blocking = Payment.objects.filter(status__in=["pending_gateway", "failed"]).count()
    if blocking:
        raise RuntimeError(
            f"{blocking} cobrança(s) em pending_gateway/failed: rode `reconcile_payments` "
            "e resolva as falhas antes de reverter."
        )
    Payment.objects.filter(status="awaiting_payment").update(status="pending")


class Migration(migrations.Migration):
    dependencies = [("payments", "0001_initial")]

    operations = [
        migrations.AlterField(
            model_name="payment",
            name="external_id",
            field=models.CharField(blank=True, max_length=64, null=True, unique=True),
        ),
        migrations.AddField(
            model_name="payment",
            name="gateway_attempts",
            field=models.PositiveSmallIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="payment",
            name="gateway_lease_until",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="payment",
            name="last_error",
            field=models.CharField(blank=True, default="", max_length=200),
        ),
        migrations.AlterField(
            model_name="payment",
            name="status",
            field=models.CharField(
                choices=[
                    ("pending_gateway", "Registrando no provedor"),
                    ("awaiting_payment", "Aguardando pagamento"),
                    ("confirmed", "Confirmado"),
                    ("received", "Recebido"),
                    ("overdue", "Vencido"),
                    ("refunded", "Estornado"),
                    ("cancelled", "Cancelado"),
                    ("failed", "Falhou no provedor"),
                ],
                db_index=True,
                default="pending_gateway",
                max_length=20,
            ),
        ),
        migrations.RunPython(forwards, backwards),
    ]

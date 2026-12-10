"""Proteção do CPF, fase 2 de 3 (BACKFILL): cifra os CPFs existentes e calcula o índice.

Idempotente (só processa linhas ainda sem `cpf_hash`) e em lotes, para tabelas grandes.
Reversível: o reverse decifra de volta para `cpf` (rollback seguro antes da fase 3).
"""

from django.db import migrations

from apps.core.crypto import blind_index, decrypt, encrypt

BATCH_SIZE = 500
CPF_INDEX_PURPOSE = "patient.cpf"  # congelado aqui: migrations não importam o model atual


def forwards(apps, schema_editor):
    Patient = apps.get_model("patients", "Patient")
    pending = Patient.objects.filter(cpf_hash__isnull=True).order_by("pk")
    while batch := list(pending[:BATCH_SIZE]):
        for patient in batch:
            patient.cpf_encrypted = encrypt(patient.cpf)
            patient.cpf_hash = blind_index(patient.cpf, purpose=CPF_INDEX_PURPOSE)
        Patient.objects.bulk_update(batch, ["cpf_encrypted", "cpf_hash"])


def backwards(apps, schema_editor):
    Patient = apps.get_model("patients", "Patient")
    patients = list(Patient.objects.exclude(cpf_encrypted__isnull=True))
    for patient in patients:
        patient.cpf = decrypt(patient.cpf_encrypted)
        patient.cpf_encrypted = None
        patient.cpf_hash = None
    Patient.objects.bulk_update(patients, ["cpf", "cpf_encrypted", "cpf_hash"], BATCH_SIZE)


class Migration(migrations.Migration):
    dependencies = [("patients", "0003_cpf_protection_expand")]

    operations = [migrations.RunPython(forwards, backwards)]

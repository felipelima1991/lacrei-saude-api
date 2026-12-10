"""Recifra os CPFs com a chave Fernet atual e recalcula o blind index.

Uso na rotação de chaves (detalhes em docs/data-protection.md):

1. Fernet: coloque a chave nova NA FRENTE em FIELD_ENCRYPTION_KEYS, mantendo a antiga
   atrás (`nova,antiga`), faça o deploy e rode este comando. Depois remova a antiga.
2. Blind index: o HMAC não é reversível, então o índice novo só pode ser calculado a partir
   do CPF decifrado. Troque BLIND_INDEX_KEY e rode este comando ANTES de liberar tráfego
   (até lá, buscas e a checagem de unicidade usam a chave nova contra índices antigos).

Idempotente e em lotes curtos: cada lote é uma transação própria, então uma interrupção
não perde trabalho e o comando pode ser rodado de novo.
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.core.crypto import decrypt, rotate
from apps.patients.models import Patient, cpf_index


class Command(BaseCommand):
    help = "Recifra o CPF dos pacientes com a chave atual e recalcula o blind index."

    def add_arguments(self, parser):
        parser.add_argument("--batch-size", type=int, default=500)
        parser.add_argument(
            "--dry-run", action="store_true", help="Só confere se tudo decifra; não grava."
        )

    def handle(self, *args, batch_size: int, dry_run: bool, **options):
        last_pk = None
        total = changed = 0
        while True:
            with transaction.atomic():
                rows = Patient.objects.select_for_update().order_by("pk")
                if last_pk is not None:
                    rows = rows.filter(pk__gt=last_pk)
                batch = list(rows.only("pk", "cpf_encrypted", "cpf_hash")[:batch_size])
                if not batch:
                    break
                dirty = []
                for patient in batch:
                    new_hash = cpf_index(decrypt(patient.cpf_encrypted))
                    new_token = rotate(patient.cpf_encrypted)
                    if new_hash != patient.cpf_hash:
                        changed += 1
                    patient.cpf_hash = new_hash
                    patient.cpf_encrypted = new_token
                    dirty.append(patient)
                if not dry_run:
                    Patient.objects.bulk_update(dirty, ["cpf_encrypted", "cpf_hash"])
                total += len(batch)
                last_pk = batch[-1].pk

        verb = "conferidos" if dry_run else "recifrados"
        self.stdout.write(
            self.style.SUCCESS(f"{total} pacientes {verb}; {changed} com blind index novo.")
        )

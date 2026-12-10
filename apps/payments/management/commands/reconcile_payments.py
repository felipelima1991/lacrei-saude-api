"""Resolve cobranças presas em `pending_gateway`.

Uma cobrança fica presa quando a chamada ao provedor deu timeout ou o processo morreu no
meio. A cobrança pode ou não existir no provedor, e só ele sabe. O comando procura cada uma
pelo externalReference (o id da consulta):

- encontrou: grava o id e a URL da fatura, e a cobrança vira `awaiting_payment`;
- não encontrou: vira `failed`, e a parte interessada pode pedir a cobrança de novo.

Nunca cria cobranças. Seguro para rodar em paralelo: usa SELECT ... FOR UPDATE SKIP LOCKED
e respeita o lease de tentativas em andamento. Na AWS, rode como tarefa agendada do ECS
(EventBridge Scheduler), por exemplo a cada 5 minutos.
"""

from datetime import timedelta

from django.core.management.base import BaseCommand

from apps.payments.services.asaas_service import get_gateway
from apps.payments.services.payment_service import PaymentService


class Command(BaseCommand):
    help = "Reconcilia com o provedor as cobranças presas em pending_gateway."

    def add_arguments(self, parser):
        parser.add_argument(
            "--older-than",
            type=int,
            default=120,
            help="Só cobranças sem atualização há pelo menos N segundos (padrão: 120).",
        )

    def handle(self, *args, older_than: int, **options):
        outcome = PaymentService(get_gateway()).reconcile_pending(
            older_than=timedelta(seconds=older_than)
        )
        summary = ", ".join(
            f"{key}={outcome[key]}" for key in ("recovered", "failed", "gateway_error", "skipped")
        )
        self.stdout.write(self.style.SUCCESS(f"Reconciliação concluída: {summary}"))

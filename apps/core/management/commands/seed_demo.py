"""Popula o banco com dados de demonstração e um usuário por perfil para testar a API.

Uso: python manage.py seed_demo [--password SENHA]
Idempotente: rodar de novo não duplica registros. Todos os usuários recebem a mesma senha:
- demo   -> admin (vê tudo)
- maria  -> profissional "Dra. Maria Fernanda"
- rafael -> profissional "Dr. Rafael Andrade"
- alex   -> paciente "Alex Souza"
- bia    -> paciente "Bia Lima"
"""

import secrets
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.appointments.models import Appointment
from apps.patients.models import Patient, cpf_index
from apps.professionals.models import Professional

DEMO_USERNAME = "demo"
PROFESSIONAL_USERNAMES = ["maria", "rafael"]
PATIENT_USERNAMES = ["alex", "bia"]

PROFESSIONALS = [
    {
        "social_name": "Dra. Maria Fernanda",
        "profession": "Psicologia",
        "address": "Av. Paulista, 1000 - São Paulo/SP",
        "contact": "+5511912345678",
        "asaas_wallet_id": "wal-demo-maria",
    },
    {
        "social_name": "Dr. Rafael Andrade",
        "profession": "Endocrinologia",
        "address": "Rua da Bahia, 500 - Belo Horizonte/MG",
        "contact": "rafael.andrade@demo.lacrei.test",
        "asaas_wallet_id": "",  # sem carteira: demonstra o 422 na cobrança
    },
]
PATIENTS = [
    # CPFs válidos de exemplo (dígitos verificadores corretos), sem titular real conhecido.
    {"social_name": "Alex Souza", "cpf": "52998224725", "email": "alex@demo.lacrei.test"},
    {"social_name": "Bia Lima", "cpf": "11144477735", "email": "bia@demo.lacrei.test"},
]


class Command(BaseCommand):
    help = "Cria dados de demonstração e o usuário 'demo' (bloqueado quando DEBUG=False)."

    def add_arguments(self, parser):
        parser.add_argument("--password", help="Senha do usuário demo (padrão: aleatória).")
        parser.add_argument(
            "--force", action="store_true", help="Permite rodar com DEBUG=False (não use em prod)."
        )

    @transaction.atomic
    def handle(self, *args, **options):
        if not settings.DEBUG and not options["force"]:
            raise CommandError("seed_demo só roda com DEBUG=True (ou --force, fora de produção).")

        password = options["password"] or secrets.token_urlsafe(12)
        self._user(DEMO_USERNAME, password, is_staff=True)

        professionals = [
            Professional.objects.update_or_create(
                contact=data["contact"], defaults={**data, "user": self._user(username, password)}
            )[0]
            for data, username in zip(PROFESSIONALS, PROFESSIONAL_USERNAMES, strict=True)
        ]
        # O CPF só é buscável pelo blind index; update_or_create(cpf=...) não existe mais.
        patients = [
            Patient.objects.update_or_create(
                cpf_hash=cpf_index(data["cpf"]),
                defaults={**data, "user": self._user(username, password)},
            )[0]
            for data, username in zip(PATIENTS, PATIENT_USERNAMES, strict=True)
        ]

        base = (timezone.now() + timedelta(days=7)).replace(minute=0, second=0, microsecond=0)
        plans = [
            (professionals[0], patients[0], base, Decimal("180.00"), "Primeira consulta."),
            (professionals[0], patients[1], base + timedelta(hours=1), Decimal("180.00"), ""),
            (professionals[1], patients[0], base + timedelta(days=1), Decimal("250.00"), ""),
        ]
        for professional, patient, date, price, notes in plans:
            Appointment.objects.get_or_create(
                professional=professional,
                patient=patient,
                status=Appointment.Status.SCHEDULED,
                defaults={"date": date, "price": price, "notes": notes},
            )

        self.stdout.write(self.style.SUCCESS("Dados de demonstração prontos."))
        self.stdout.write(
            f"  {Professional.objects.count()} profissionais, {Patient.objects.count()} "
            f"pacientes, {Appointment.objects.count()} consultas"
        )
        self.stdout.write(f"  Usuário: {DEMO_USERNAME} (admin)  Senha: {password}")
        self.stdout.write(
            f"  Profissionais: {', '.join(PROFESSIONAL_USERNAMES)}  |  "
            f"Pacientes: {', '.join(PATIENT_USERNAMES)}  (mesma senha)"
        )
        self.stdout.write("  Token: POST /api/v1/auth/token/  |  Docs: /api/docs/")

    @staticmethod
    def _user(username: str, password: str, *, is_staff: bool = False):
        user, _ = get_user_model().objects.get_or_create(username=username)
        user.is_staff = is_staff
        user.set_password(password)
        user.save()
        return user

from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings

from apps.appointments.models import Appointment
from apps.patients.models import Patient
from apps.professionals.models import Professional


@override_settings(DEBUG=True)
class SeedDemoTests(TestCase):
    def run_seed(self, *args) -> str:
        out = StringIO()
        call_command("seed_demo", *args, stdout=out)
        return out.getvalue()

    def test_creates_data_and_working_login(self):
        output = self.run_seed("--password", "Senha-Demo-123!")
        self.assertIn("Senha: Senha-Demo-123!", output)
        self.assertEqual(Professional.objects.count(), 2)
        self.assertEqual(Patient.objects.count(), 2)
        self.assertEqual(Appointment.objects.count(), 3)
        response = self.client.post(
            "/api/v1/auth/token/",
            {"username": "demo", "password": "Senha-Demo-123!"},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)

    def test_creates_one_login_per_profile(self):
        self.run_seed("--password", "Senha-Demo-123!")
        maria = Professional.objects.get(social_name="Dra. Maria Fernanda")
        alex = Patient.objects.get(social_name="Alex Souza")
        self.assertEqual(maria.user.username, "maria")
        self.assertEqual(alex.user.username, "alex")
        self.assertTrue(get_user_model().objects.get(username="demo").is_staff)
        self.assertFalse(maria.user.is_staff)

    def test_is_idempotent(self):
        self.run_seed()
        self.run_seed()
        self.assertEqual(Professional.objects.count(), 2)
        self.assertEqual(Appointment.objects.count(), 3)

    def test_generates_random_password_when_not_given(self):
        self.assertNotIn("Senha: None", self.run_seed())

    @override_settings(DEBUG=False)
    def test_refuses_to_run_without_debug(self):
        with self.assertRaises(CommandError):
            self.run_seed()
        self.assertEqual(Professional.objects.count(), 0)

    @override_settings(DEBUG=False)
    def test_force_flag_allows_non_debug(self):
        self.run_seed("--force")
        self.assertEqual(Professional.objects.count(), 2)

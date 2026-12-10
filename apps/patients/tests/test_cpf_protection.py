from io import StringIO
from unittest import mock

from django.core.cache import cache
from django.core.management import call_command
from django.db import connection
from django.test import TestCase, override_settings

from apps.core.crypto import decrypt
from apps.core.testing import AuthenticatedAPITestCase, make_patient, make_user
from apps.patients.models import Patient, cpf_index
from apps.patients.views import CpfSearchThrottle

URL = "/api/v1/patients/"
SEARCH_URL = f"{URL}search-by-cpf/"
CPF = "52998224725"
OLD_KEY = "dGVzdC1vbmx5LW9sZC1rZXktZm9yLXJvdGF0aW9uISE="
CURRENT_KEY = "dGVzdC1vbmx5LWZlcm5ldC1rZXktbm90LXNlY3JldCE="


class CpfAtRestTests(TestCase):
    def test_database_never_holds_plain_cpf(self):
        patient = make_patient(cpf=CPF)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT cpf_encrypted, cpf_hash FROM patients_patient WHERE id = %s",
                [patient.pk],
            )
            encrypted, index = cursor.fetchone()
        self.assertNotIn(CPF, encrypted)
        self.assertNotIn(CPF, index)
        self.assertEqual(decrypt(encrypted), CPF)
        self.assertEqual(index, cpf_index(CPF))

    def test_model_exposes_plain_and_masked_cpf_only_in_memory(self):
        patient = Patient.objects.get(pk=make_patient(cpf=CPF).pk)
        self.assertEqual(patient.cpf, CPF)
        self.assertEqual(patient.cpf_masked, "***.982.247-**")

    def test_exact_lookup_through_blind_index(self):
        patient = make_patient(cpf=CPF)
        make_patient()
        self.assertEqual(list(Patient.objects.with_cpf(CPF)), [patient])


class CpfUniquenessTests(AuthenticatedAPITestCase):
    def test_update_with_own_cpf_is_not_a_duplicate(self):
        patient = make_patient(cpf=CPF)
        response = self.client.patch(
            f"{URL}{patient.pk}/", {"cpf": "529.982.247-25"}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.content)

    def test_cpf_change_is_still_refused(self):
        patient = make_patient(cpf=CPF)
        response = self.client.patch(f"{URL}{patient.pk}/", {"cpf": "11144477735"}, format="json")
        self.assertIn("cpf", self.assert_error(response, 400)["details"])

    def test_database_constraint_backs_the_validator(self):
        """Duas requisições simultâneas passam pela validação; a constraint UNIQUE do
        índice barra a segunda (o handler de erros responde 409)."""
        make_patient(cpf=CPF)
        with mock.patch(
            "apps.patients.serializers.PatientSerializer.validate_cpf", side_effect=lambda v: CPF
        ):
            response = self.client.post(
                URL, {"social_name": "X", "cpf": CPF, "email": "x@x.com"}, format="json"
            )
        self.assert_error(response, 409)


class CpfSearchTests(AuthenticatedAPITestCase):
    def test_admin_finds_patient_with_masked_cpf(self):
        patient = make_patient(cpf=CPF)
        response = self.client.post(SEARCH_URL, {"cpf": "529.982.247-25"}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual(body["id"], str(patient.pk))
        self.assertEqual(body["cpf_masked"], "***.982.247-**")
        self.assertNotIn(CPF, response.content.decode())

    def test_unknown_cpf_is_404(self):
        make_patient(cpf=CPF)
        response = self.client.post(SEARCH_URL, {"cpf": "11144477735"}, format="json")
        self.assert_error(response, 404)

    def test_invalid_cpf_is_400(self):
        response = self.client.post(SEARCH_URL, {"cpf": "123"}, format="json")
        self.assertIn("cpf", self.assert_error(response, 400)["details"])

    def test_cpf_in_query_string_is_not_accepted(self):
        response = self.client.get(f"{SEARCH_URL}?cpf={CPF}")
        self.assert_error(response, 405)

    def test_non_admin_is_forbidden_even_for_own_cpf(self):
        user = make_user()
        make_patient(cpf=CPF, user=user)
        self.login(user)
        response = self.client.post(SEARCH_URL, {"cpf": CPF}, format="json")
        self.assert_error(response, 403)

    def test_anonymous_is_unauthorized(self):
        self.client.force_authenticate(user=None)
        self.client.credentials()
        response = self.client.post(SEARCH_URL, {"cpf": CPF}, format="json")
        self.assert_error(response, 401)

    def test_is_rate_limited(self):
        cache.clear()
        self.addCleanup(cache.clear)
        rates = {"cpf_search": "2/minute"}
        with mock.patch.object(CpfSearchThrottle, "THROTTLE_RATES", rates):
            codes = [
                self.client.post(SEARCH_URL, {"cpf": CPF}, format="json").status_code
                for _ in range(3)
            ]
        self.assertEqual(codes, [404, 404, 429])


class RotatePatientCryptoTests(TestCase):
    def run_command(self, *args):
        out = StringIO()
        call_command("rotate_patient_crypto", *args, stdout=out)
        return out.getvalue()

    def test_reencrypts_with_new_key(self):
        with override_settings(FIELD_ENCRYPTION_KEYS=[OLD_KEY]):
            patient = make_patient(cpf=CPF)
        with override_settings(FIELD_ENCRYPTION_KEYS=[CURRENT_KEY, OLD_KEY]):
            output = self.run_command("--batch-size", "1")
        self.assertIn("1 pacientes recifrados", output)
        with override_settings(FIELD_ENCRYPTION_KEYS=[CURRENT_KEY]):
            self.assertEqual(Patient.objects.get(pk=patient.pk).cpf, CPF)

    def test_recomputes_blind_index_after_key_change(self):
        patient = make_patient(cpf=CPF)
        new_key = "new-blind-index-key-at-least-32-characters-long"
        with override_settings(BLIND_INDEX_KEY=new_key):
            output = self.run_command()
            self.assertIn("1 com blind index novo", output)
            self.assertEqual(list(Patient.objects.with_cpf(CPF)), [patient])

    def test_dry_run_writes_nothing(self):
        patient = make_patient(cpf=CPF)
        before = Patient.objects.get(pk=patient.pk).cpf_encrypted
        output = self.run_command("--dry-run")
        self.assertIn("1 pacientes conferidos", output)
        self.assertEqual(Patient.objects.get(pk=patient.pk).cpf_encrypted, before)

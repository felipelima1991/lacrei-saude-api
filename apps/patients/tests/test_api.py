import json

from apps.core.testing import AuthenticatedAPITestCase, make_appointment, make_patient, valid_cpf
from apps.patients.models import Patient

URL = "/api/v1/patients/"
CPF = "529.982.247-25"


class PatientCreateTests(AuthenticatedAPITestCase):
    def test_create_stores_normalized_cpf_but_never_returns_it(self):
        response = self.client.post(
            URL,
            {"social_name": "<b>Alex</b>", "cpf": CPF, "email": "Alex@Mail.COM"},
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.content)
        body = response.json()
        self.assertNotIn("cpf", body)
        self.assertEqual(body["cpf_masked"], "***.982.247-**")
        self.assertEqual(body["social_name"], "Alex")
        self.assertEqual(body["email"], "alex@mail.com")
        self.assertEqual(Patient.objects.get(pk=body["id"]).cpf, "52998224725")

    def test_raw_cpf_digits_do_not_appear_anywhere_in_response(self):
        response = self.client.post(
            URL, {"social_name": "Alex", "cpf": CPF, "email": "a@b.com"}, format="json"
        )
        self.assertNotIn("52998224725", response.content.decode())
        self.assertNotIn("529.982", response.content.decode())

    def test_cpf_is_required_on_create(self):
        response = self.client.post(URL, {"social_name": "X", "email": "x@x.com"}, format="json")
        self.assertIn("cpf", self.assert_error(response, 400)["details"])

    def test_invalid_cpf(self):
        response = self.client.post(
            URL, {"social_name": "X", "cpf": "529.982.247-24", "email": "x@x.com"}, format="json"
        )
        self.assertIn("cpf", self.assert_error(response, 400)["details"])

    def test_duplicate_cpf_in_other_format_is_rejected(self):
        make_patient(cpf="52998224725")
        response = self.client.post(
            URL, {"social_name": "X", "cpf": CPF, "email": "x@x.com"}, format="json"
        )
        self.assertIn("cpf", self.assert_error(response, 400)["details"])

    def test_invalid_email(self):
        response = self.client.post(
            URL, {"social_name": "X", "cpf": valid_cpf(), "email": "nao-email"}, format="json"
        )
        self.assertIn("email", self.assert_error(response, 400)["details"])


class PatientReadTests(AuthenticatedAPITestCase):
    def test_list_has_no_cpf_at_all(self):
        make_patient()
        body = self.client.get(URL).json()
        self.assertEqual(body["count"], 1)
        self.assertEqual(
            set(body["results"][0]), {"id", "social_name", "email", "created_at", "updated_at"}
        )

    def test_detail_has_only_masked_cpf(self):
        patient = make_patient(cpf="52998224725")
        body = self.client.get(f"{URL}{patient.pk}/").json()
        self.assertNotIn("cpf", body)
        self.assertEqual(body["cpf_masked"], "***.982.247-**")

    def test_asaas_customer_id_is_not_exposed(self):
        patient = make_patient(asaas_customer_id="cus_123")
        self.assertNotIn("cus_123", json.dumps(self.client.get(f"{URL}{patient.pk}/").json()))

    def test_filter_by_social_name(self):
        make_patient(social_name="Alex Souza")
        make_patient(social_name="Bia Lima")
        self.assertEqual(self.client.get(URL, {"social_name": "souza"}).json()["count"], 1)

    def test_filtering_by_cpf_is_not_supported(self):
        # Proposital: CPF em query string vai parar em logs de proxy/CDN.
        make_patient(cpf="52998224725")
        make_patient()
        self.assertEqual(self.client.get(URL, {"cpf": "52998224725"}).json()["count"], 2)


class PatientUpdateTests(AuthenticatedAPITestCase):
    def setUp(self):
        super().setUp()
        self.patient = make_patient(cpf="52998224725")
        self.url = f"{URL}{self.patient.pk}/"

    def test_patch_without_cpf(self):
        response = self.client.patch(self.url, {"email": "novo@mail.com"}, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["email"], "novo@mail.com")

    def test_put_without_resending_cpf(self):
        response = self.client.put(
            self.url, {"social_name": "Novo Nome", "email": "n@mail.com"}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.content)

    def test_resending_same_cpf_is_allowed(self):
        response = self.client.patch(self.url, {"cpf": CPF}, format="json")
        self.assertEqual(response.status_code, 200)

    def test_cpf_cannot_be_changed(self):
        response = self.client.patch(self.url, {"cpf": valid_cpf()}, format="json")
        self.assertIn("cpf", self.assert_error(response, 400)["details"])
        self.patient.refresh_from_db()
        self.assertEqual(self.patient.cpf, "52998224725")


class PatientDeleteTests(AuthenticatedAPITestCase):
    def test_delete_without_appointments(self):
        patient = make_patient()
        self.assertEqual(self.client.delete(f"{URL}{patient.pk}/").status_code, 204)

    def test_delete_with_appointments_returns_409(self):
        appointment = make_appointment()
        self.assert_error(self.client.delete(f"{URL}{appointment.patient_id}/"), 409, "conflict")
        self.assertTrue(Patient.objects.filter(pk=appointment.patient_id).exists())

from apps.appointments.models import Appointment
from apps.core.testing import (
    AuthenticatedAPITestCase,
    make_appointment,
    make_professional,
)
from apps.professionals.models import Professional

URL = "/api/v1/professionals/"


def payload(**overrides):
    data = {
        "social_name": "Dra. Ana Silva",
        "profession": "Psicóloga",
        "address": "Rua A, 10 - São Paulo/SP",
        "contact": "(11) 91234-5678",
    }
    data.update(overrides)
    return data


class ProfessionalCRUDTests(AuthenticatedAPITestCase):
    def test_create_returns_201_with_uuid_and_normalized_contact(self):
        response = self.client.post(URL, payload(), format="json")
        self.assertEqual(response.status_code, 201, response.content)
        body = response.json()
        self.assertRegex(body["id"], r"^[0-9a-f-]{36}$")
        self.assertEqual(body["contact"], "+5511912345678")
        self.assertEqual(body["asaas_wallet_id"], "")
        self.assertTrue(Professional.objects.filter(pk=body["id"]).exists())

    def test_required_fields(self):
        error = self.assert_error(self.client.post(URL, {}, format="json"), 400, "validation_error")
        self.assertEqual(set(error["details"]), {"social_name", "profession", "address", "contact"})

    def test_list_is_paginated_and_ordered_by_social_name(self):
        make_professional(social_name="Zé")
        make_professional(social_name="Ana")
        body = self.client.get(URL).json()
        self.assertEqual(body["count"], 2)
        self.assertEqual([p["social_name"] for p in body["results"]], ["Ana", "Zé"])

    def test_retrieve(self):
        professional = make_professional()
        response = self.client.get(f"{URL}{professional.pk}/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["social_name"], professional.social_name)

    def test_put_keeps_own_contact_without_uniqueness_conflict(self):
        professional = make_professional(contact="+5511912345678")
        response = self.client.put(
            f"{URL}{professional.pk}/", payload(profession="Psiquiatra"), format="json"
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["profession"], "Psiquiatra")

    def test_patch(self):
        professional = make_professional()
        response = self.client.patch(
            f"{URL}{professional.pk}/", {"asaas_wallet_id": "wal-abc-1"}, format="json"
        )
        self.assertEqual(response.status_code, 200)
        professional.refresh_from_db()
        self.assertEqual(professional.asaas_wallet_id, "wal-abc-1")

    def test_id_is_read_only(self):
        response = self.client.post(
            URL, payload(id="00000000-0000-0000-0000-000000000001"), format="json"
        )
        self.assertNotEqual(response.json()["id"], "00000000-0000-0000-0000-000000000001")

    def test_delete_without_appointments(self):
        professional = make_professional()
        self.assertEqual(self.client.delete(f"{URL}{professional.pk}/").status_code, 204)
        self.assertFalse(Professional.objects.filter(pk=professional.pk).exists())

    def test_delete_with_appointments_returns_409_and_keeps_history(self):
        appointment = make_appointment()
        response = self.client.delete(f"{URL}{appointment.professional_id}/")
        self.assert_error(response, 409, "conflict")
        self.assertTrue(Appointment.objects.filter(pk=appointment.pk).exists())

    def test_unknown_id_returns_404(self):
        response = self.client.get(f"{URL}00000000-0000-0000-0000-000000000000/")
        self.assert_error(response, 404, "not_found")


class ProfessionalValidationTests(AuthenticatedAPITestCase):
    def test_contact_uniqueness_compares_normalized_value(self):
        make_professional(contact="+5511912345678")
        response = self.client.post(URL, payload(contact="11 91234-5678"), format="json")
        error = self.assert_error(response, 400, "validation_error")
        self.assertIn("contact", error["details"])

    def test_invalid_contact(self):
        response = self.client.post(URL, payload(contact="123"), format="json")
        self.assertIn("contact", self.assert_error(response, 400)["details"])

    def test_wallet_id_rejects_unexpected_characters(self):
        response = self.client.post(URL, payload(asaas_wallet_id="<script>"), format="json")
        self.assertIn("asaas_wallet_id", self.assert_error(response, 400)["details"])

    def test_max_length_is_enforced(self):
        response = self.client.post(URL, payload(social_name="a" * 151), format="json")
        self.assertIn("social_name", self.assert_error(response, 400)["details"])


class ProfessionalSecurityTests(AuthenticatedAPITestCase):
    def test_stored_xss_is_stripped_from_all_text_fields(self):
        response = self.client.post(
            URL,
            payload(
                social_name="  <script>alert(1)</script>Dra.   Ana ",
                profession='Psicóloga <img src=x onerror="alert(1)">',
                address="Rua A & B, 10",
            ),
            format="json",
        )
        body = response.json()
        self.assertEqual(body["social_name"], "Dra. Ana")
        self.assertEqual(body["profession"], "Psicóloga")
        self.assertEqual(body["address"], "Rua A & B, 10")

    def test_payload_that_is_only_html_is_rejected_as_blank(self):
        response = self.client.post(URL, payload(social_name="<b></b>"), format="json")
        self.assertIn("social_name", self.assert_error(response, 400)["details"])

    def test_sql_injection_in_filter_is_treated_as_literal(self):
        make_professional(social_name="Ana")
        for payload_ in ["' OR 1=1 --", "'; DROP TABLE professionals_professional; --"]:
            with self.subTest(payload=payload_):
                response = self.client.get(URL, {"social_name": payload_})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["count"], 0)
        self.assertEqual(Professional.objects.count(), 1)

    def test_sql_injection_in_body_is_stored_as_plain_text(self):
        response = self.client.post(
            URL, payload(social_name="Robert'); DROP TABLE x;--"), format="json"
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["social_name"], "Robert'); DROP TABLE x;--")


class ProfessionalFilterTests(AuthenticatedAPITestCase):
    def test_filter_by_social_name_and_profession(self):
        make_professional(social_name="Ana Souza", profession="Psicologia")
        make_professional(social_name="Bia Lima", profession="Endocrinologia")
        self.assertEqual(self.client.get(URL, {"social_name": "souza"}).json()["count"], 1)
        self.assertEqual(self.client.get(URL, {"profession": "endocrino"}).json()["count"], 1)

    def test_ordering(self):
        make_professional(social_name="Ana")
        make_professional(social_name="Zé")
        results = self.client.get(URL, {"ordering": "-social_name"}).json()["results"]
        self.assertEqual(results[0]["social_name"], "Zé")


class ProfessionalAppointmentsEndpointTests(AuthenticatedAPITestCase):
    def test_lists_only_this_professionals_appointments(self):
        professional = make_professional()
        mine = make_appointment(professional=professional)
        make_appointment()  # de outro profissional
        body = self.client.get(f"{URL}{professional.pk}/appointments/").json()
        self.assertEqual(body["count"], 1)
        self.assertEqual(body["results"][0]["id"], str(mine.pk))
        self.assertNotIn("notes", body["results"][0])

    def test_supports_status_filter(self):
        professional = make_professional()
        make_appointment(professional=professional)
        make_appointment(professional=professional, status=Appointment.Status.CANCELLED)
        url = f"{URL}{professional.pk}/appointments/"
        self.assertEqual(self.client.get(url, {"status": "cancelled"}).json()["count"], 1)

    def test_unknown_professional_returns_404(self):
        response = self.client.get(f"{URL}00000000-0000-0000-0000-000000000000/appointments/")
        self.assert_error(response, 404, "not_found")

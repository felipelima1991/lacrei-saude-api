"""BOLA/IDOR em consultas: só as partes (e o admin) leem e alteram, com regras por campo."""

from decimal import Decimal

from apps.appointments.models import Appointment
from apps.core.testing import AccessControlTestCase, future, make_patient

URL = "/api/v1/appointments/"


def detail(appointment) -> str:
    return f"{URL}{appointment.pk}/"


class AppointmentScopeTests(AccessControlTestCase):
    def list_ids(self) -> set[str]:
        return {row["id"] for row in self.client.get(URL).json()["results"]}

    def test_each_party_lists_only_own_appointments(self):
        self.login(self.pat_a_user)
        self.assertEqual(self.list_ids(), {str(self.appt_a.pk)})
        self.login(self.prof_b_user)
        self.assertEqual(self.list_ids(), {str(self.appt_b.pk)})
        self.login(self.outsider)
        self.assertEqual(self.list_ids(), set())
        self.login(self.admin)
        self.assertEqual(self.list_ids(), {str(self.appt_a.pk), str(self.appt_b.pk)})

    def test_filter_by_other_professional_does_not_leak(self):
        self.login(self.pat_a_user)
        response = self.client.get(URL, {"professional_id": str(self.prof_b.pk)})
        self.assertEqual(response.json()["count"], 0)

    def test_parties_read_details_including_notes(self):
        for user in (self.pat_a_user, self.prof_a_user):
            self.login(user)
            response = self.client.get(detail(self.appt_a))
            self.assertEqual(response.status_code, 200)
            self.assertIn("notes", response.json())


class AppointmentThirdPartyTests(AccessControlTestCase):
    """Tudo o que o mundo A tenta contra a consulta do mundo B responde 404."""

    def full_payload(self) -> dict:
        return {
            "date": future(days=40).isoformat(),
            "professional": str(self.prof_b.pk),
            "patient": str(self.pat_b.pk),
            "price": "1.00",
        }

    def attempts(self):
        yield "GET", self.client.get(detail(self.appt_b))
        yield "PUT", self.client.put(detail(self.appt_b), self.full_payload(), format="json")
        yield "PATCH", self.client.patch(detail(self.appt_b), {"notes": "x"}, format="json")
        yield "DELETE", self.client.delete(detail(self.appt_b))

    def test_patient_cannot_touch_other_appointment(self):
        self.login(self.pat_a_user)
        for method, response in self.attempts():
            with self.subTest(method=method):
                self.assert_denied(response, 404)

    def test_professional_cannot_touch_other_appointment(self):
        self.login(self.prof_a_user)
        for method, response in self.attempts():
            with self.subTest(method=method):
                self.assert_denied(response, 404)

    def test_other_appointment_is_unchanged(self):
        self.login(self.prof_a_user)
        list(self.attempts())
        self.appt_b.refresh_from_db()
        self.assertEqual(self.appt_b.price, Decimal("150.00"))
        self.assertEqual(self.appt_b.notes, "")


class AppointmentCreateByRoleTests(AccessControlTestCase):
    def payload(self, **overrides) -> dict:
        data = {
            "date": future(days=50).isoformat(),
            "professional": str(self.prof_a.pk),
            "patient": str(self.pat_a.pk),
        }
        data.update(overrides)
        return data

    def test_patient_books_for_self_without_price(self):
        self.login(self.pat_a_user)
        response = self.client.post(
            URL, self.payload(professional=str(self.prof_b.pk)), format="json"
        )
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()["price"], "0.00")

    def test_patient_cannot_set_price(self):
        self.login(self.pat_a_user)
        response = self.client.post(URL, self.payload(price="0.01"), format="json")
        self.assert_denied(response, 403)

    def test_patient_cannot_book_for_someone_else_and_learns_nothing(self):
        self.login(self.pat_a_user)
        foreign = self.client.post(URL, self.payload(patient=str(self.pat_b.pk)), format="json")
        missing = self.client.post(
            URL, self.payload(patient="00000000-0000-0000-0000-000000000000"), format="json"
        )
        # Mesma resposta para "existe, mas não é seu" e "não existe": sem enumeração.
        foreign_error = self.assert_error(foreign, 400, "validation_error")
        missing_error = self.assert_error(missing, 400, "validation_error")
        self.assertEqual(foreign_error["details"].keys(), missing_error["details"].keys())
        self.assertFalse(Appointment.objects.filter(patient=self.pat_b, date__gt=future(45)))

    def test_professional_books_own_patient_with_price(self):
        self.login(self.prof_a_user)
        response = self.client.post(URL, self.payload(price="200.00"), format="json")
        self.assertEqual(response.status_code, 201, response.content)

    def test_professional_cannot_book_in_another_agenda(self):
        self.login(self.prof_a_user)
        response = self.client.post(
            URL, self.payload(professional=str(self.prof_b.pk), price="200.00"), format="json"
        )
        self.assert_denied(response, 403)

    def test_professional_cannot_book_patient_he_does_not_attend(self):
        self.login(self.prof_a_user)
        stranger = make_patient()
        response = self.client.post(
            URL, self.payload(patient=str(stranger.pk), price="200.00"), format="json"
        )
        error = self.assert_error(response, 400, "validation_error")
        self.assertIn("patient", error["details"])

    def test_user_without_profile_cannot_book(self):
        self.login(self.outsider)
        self.assert_denied(self.client.post(URL, self.payload(price="1.00"), format="json"), 403)


class AppointmentUpdateByRoleTests(AccessControlTestCase):
    def patch(self, data):
        return self.client.patch(detail(self.appt_a), data, format="json")

    def test_patient_can_cancel_reschedule_and_annotate(self):
        self.login(self.pat_a_user)
        response = self.patch({"date": future(days=60).isoformat(), "notes": "Chego 10 min antes."})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.patch({"status": "cancelled"}).status_code, 200)

    def test_patient_cannot_change_price_or_complete(self):
        self.login(self.pat_a_user)
        self.assert_denied(self.patch({"price": "0.00"}), 403)
        self.assert_denied(self.patch({"status": "completed"}), 403)
        self.appt_a.refresh_from_db()
        self.assertEqual(self.appt_a.price, Decimal("150.00"))

    def test_parties_cannot_transfer_appointment(self):
        self.login(self.pat_a_user)
        self.assert_denied(self.patch({"professional": str(self.prof_b.pk)}), 403)
        self.login(self.prof_a_user)
        other_patient = make_patient()
        # Paciente fora do escopo do profissional: 400 (não revela que existe).
        self.assert_error(self.patch({"patient": str(other_patient.pk)}), 400)

    def test_professional_sets_price_and_completes(self):
        self.login(self.prof_a_user)
        self.assertEqual(self.patch({"price": "180.00"}).status_code, 200)
        self.assertEqual(self.patch({"status": "completed"}).status_code, 200)

    def test_unchanged_fields_in_put_are_allowed_for_patient(self):
        self.login(self.pat_a_user)
        payload = {
            "date": self.appt_a.date.isoformat(),
            "professional": str(self.prof_a.pk),
            "patient": str(self.pat_a.pk),
            "price": str(self.appt_a.price),
            "notes": "Atualizado via PUT.",
        }
        response = self.client.put(detail(self.appt_a), payload, format="json")
        self.assertEqual(response.status_code, 200, response.content)

    def test_parties_cannot_delete(self):
        for user in (self.pat_a_user, self.prof_a_user):
            self.login(user)
            self.assert_denied(self.client.delete(detail(self.appt_a)), 403)
        self.assertTrue(Appointment.objects.filter(pk=self.appt_a.pk).exists())

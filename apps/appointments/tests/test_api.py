from datetime import timedelta
from unittest import mock

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.appointments.models import Appointment
from apps.core.testing import (
    AuthenticatedAPITestCase,
    future,
    make_appointment,
    make_patient,
    make_professional,
)

URL = "/api/v1/appointments/"


class AppointmentTestCase(AuthenticatedAPITestCase):
    def setUp(self):
        super().setUp()
        self.professional = make_professional()
        self.patient = make_patient()

    def payload(self, **overrides):
        data = {
            "date": future().isoformat(),
            "professional": str(self.professional.pk),
            "patient": str(self.patient.pk),
            "price": "150.00",
        }
        data.update(overrides)
        return data


class AppointmentCreateTests(AppointmentTestCase):
    def test_create_returns_201_with_embedded_summaries(self):
        response = self.client.post(URL, self.payload(notes="Trazer exames."), format="json")
        self.assertEqual(response.status_code, 201, response.content)
        body = response.json()
        self.assertEqual(body["status"], "scheduled")
        self.assertEqual(body["price"], "150.00")
        self.assertEqual(body["notes"], "Trazer exames.")
        self.assertEqual(
            body["professional_detail"],
            {
                "id": str(self.professional.pk),
                "social_name": self.professional.social_name,
                "profession": self.professional.profession,
            },
        )
        self.assertEqual(
            body["patient_detail"],
            {"id": str(self.patient.pk), "social_name": self.patient.social_name},
        )

    def test_embedded_summaries_do_not_leak_contact_cpf_or_email(self):
        body = self.client.post(URL, self.payload(), format="json").json()
        self.assertNotIn("contact", body["professional_detail"])
        self.assertNotIn("cpf", str(body))
        self.assertNotIn(self.patient.email, str(body))

    def test_required_fields(self):
        error = self.assert_error(self.client.post(URL, {}, format="json"), 400)
        self.assertEqual(set(error["details"]), {"date", "professional", "patient", "price"})

    def test_past_date_is_rejected(self):
        past = (timezone.now() - timedelta(minutes=1)).isoformat()
        response = self.client.post(URL, self.payload(date=past), format="json")
        error = self.assert_error(response, 400, "validation_error")
        self.assertEqual(
            error["details"]["date"], ["A consulta deve ser agendada para uma data futura."]
        )

    def test_negative_price_is_rejected(self):
        response = self.client.post(URL, self.payload(price="-0.01"), format="json")
        self.assertIn("price", self.assert_error(response, 400)["details"])

    def test_free_appointment_is_allowed(self):
        response = self.client.post(URL, self.payload(price="0"), format="json")
        self.assertEqual(response.status_code, 201)

    def test_unknown_professional_or_patient(self):
        missing = "00000000-0000-0000-0000-000000000000"
        for field in ["professional", "patient"]:
            with self.subTest(field=field):
                response = self.client.post(URL, self.payload(**{field: missing}), format="json")
                self.assertIn(field, self.assert_error(response, 400)["details"])

    def test_notes_are_sanitized_but_keep_line_breaks(self):
        response = self.client.post(
            URL,
            self.payload(notes="Linha 1\n<img src=x onerror=alert(1)>Linha 2"),
            format="json",
        )
        self.assertEqual(response.json()["notes"], "Linha 1\nLinha 2")

    def test_notes_max_length(self):
        response = self.client.post(URL, self.payload(notes="a" * 2001), format="json")
        self.assertIn("notes", self.assert_error(response, 400)["details"])


class AppointmentSlotTests(AppointmentTestCase):
    def test_regression_double_booking_has_clear_message(self):
        # Bug encontrado na Fase 2: validador automático do DRF dizia
        # "Os campos professional, date devem criar um set único."
        date = future()
        make_appointment(professional=self.professional, date=date)
        response = self.client.post(URL, self.payload(date=date.isoformat()), format="json")
        error = self.assert_error(response, 400, "validation_error")
        self.assertEqual(
            error["details"],
            {"date": ["O profissional já possui consulta agendada neste horário."]},
        )

    def test_same_slot_with_other_professional_is_allowed(self):
        date = future()
        make_appointment(date=date)
        response = self.client.post(URL, self.payload(date=date.isoformat()), format="json")
        self.assertEqual(response.status_code, 201)

    def test_cancelled_appointment_frees_the_slot(self):
        date = future()
        make_appointment(
            professional=self.professional, date=date, status=Appointment.Status.CANCELLED
        )
        response = self.client.post(URL, self.payload(date=date.isoformat()), format="json")
        self.assertEqual(response.status_code, 201)

    def test_reactivating_into_taken_slot_is_rejected(self):
        date = future()
        make_appointment(professional=self.professional, date=date)
        cancelled = make_appointment(
            professional=self.professional, date=date, status=Appointment.Status.CANCELLED
        )
        response = self.client.patch(
            f"{URL}{cancelled.pk}/", {"status": "scheduled"}, format="json"
        )
        self.assertIn("date", self.assert_error(response, 400)["details"])

    def test_database_constraint_still_guards_when_app_check_is_bypassed(self):
        # Simula a corrida: duas requisições passam pela checagem do serializer ao mesmo
        # tempo. A UniqueConstraint parcial no banco barra a segunda -> 409, não 500.
        date = future()
        make_appointment(professional=self.professional, date=date)
        with mock.patch(
            "apps.appointments.serializers.AppointmentSerializer._validate_slot_available"
        ):
            response = self.client.post(URL, self.payload(date=date.isoformat()), format="json")
        self.assert_error(response, 409, "conflict")
        self.assertEqual(Appointment.objects.filter(date=date).count(), 1)


class AppointmentUpdateTests(AppointmentTestCase):
    def test_editing_notes_of_past_appointment_is_allowed(self):
        # Data inalterada não é revalidada: dá para registrar observações após a consulta.
        past = timezone.now() - timedelta(days=1)
        appointment = make_appointment(professional=self.professional, date=past)
        response = self.client.patch(
            f"{URL}{appointment.pk}/",
            {"notes": "Paciente compareceu.", "status": "completed"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)

    def test_moving_to_past_date_is_rejected(self):
        appointment = make_appointment()
        past = (timezone.now() - timedelta(days=1)).isoformat()
        response = self.client.patch(f"{URL}{appointment.pk}/", {"date": past}, format="json")
        self.assertIn("date", self.assert_error(response, 400)["details"])

    def test_reschedule_to_future(self):
        appointment = make_appointment()
        new_date = future(days=30)
        response = self.client.patch(
            f"{URL}{appointment.pk}/", {"date": new_date.isoformat()}, format="json"
        )
        self.assertEqual(response.status_code, 200)
        appointment.refresh_from_db()
        self.assertEqual(appointment.date, new_date)

    def test_put_full_update(self):
        appointment = make_appointment(professional=self.professional, patient=self.patient)
        response = self.client.put(
            f"{URL}{appointment.pk}/", self.payload(price="99.90"), format="json"
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["price"], "99.90")

    def test_invalid_status(self):
        appointment = make_appointment()
        response = self.client.patch(f"{URL}{appointment.pk}/", {"status": "x"}, format="json")
        self.assertIn("status", self.assert_error(response, 400)["details"])

    def test_delete(self):
        appointment = make_appointment()
        self.assertEqual(self.client.delete(f"{URL}{appointment.pk}/").status_code, 204)
        self.assertFalse(Appointment.objects.filter(pk=appointment.pk).exists())


class AppointmentReadTests(AppointmentTestCase):
    def test_list_omits_sensitive_notes(self):
        make_appointment(notes="Dado clínico sensível")
        body = self.client.get(URL).json()
        self.assertNotIn("notes", body["results"][0])
        self.assertNotIn("Dado clínico sensível", str(body))

    def test_detail_includes_notes(self):
        appointment = make_appointment(notes="Dado clínico")
        self.assertEqual(self.client.get(f"{URL}{appointment.pk}/").json()["notes"], "Dado clínico")

    def test_filter_by_professional_id(self):
        mine = make_appointment(professional=self.professional)
        make_appointment()
        body = self.client.get(URL, {"professional_id": str(self.professional.pk)}).json()
        self.assertEqual([r["id"] for r in body["results"]], [str(mine.pk)])

    def test_filter_by_patient_id(self):
        mine = make_appointment(patient=self.patient)
        make_appointment()
        body = self.client.get(URL, {"patient_id": str(self.patient.pk)}).json()
        self.assertEqual([r["id"] for r in body["results"]], [str(mine.pk)])

    def test_filter_by_date_range_and_status(self):
        make_appointment(date=future(days=2))
        make_appointment(date=future(days=20))
        make_appointment(date=future(days=21), status=Appointment.Status.CANCELLED)
        params = {"date_after": future(days=10).isoformat(), "status": "scheduled"}
        self.assertEqual(self.client.get(URL, params).json()["count"], 1)

    def test_invalid_professional_id_filter_returns_400(self):
        response = self.client.get(URL, {"professional_id": "nao-e-uuid"})
        self.assertIn("professional_id", self.assert_error(response, 400)["details"])

    def test_list_is_ordered_by_date(self):
        later = make_appointment(date=future(days=9))
        sooner = make_appointment(date=future(days=1))
        ids = [r["id"] for r in self.client.get(URL).json()["results"]]
        self.assertEqual(ids, [str(sooner.pk), str(later.pk)])

    def test_list_has_no_n_plus_one_queries(self):
        def count_queries() -> int:
            with CaptureQueriesContext(connection) as ctx:
                self.client.get(URL)
            return len(ctx.captured_queries)

        make_appointment()
        with_one = count_queries()
        for _ in range(5):
            make_appointment()
        # select_related(professional, patient): o total não cresce com o nº de linhas.
        self.assertEqual(count_queries(), with_one)

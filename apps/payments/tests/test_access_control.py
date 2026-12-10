"""BOLA/IDOR em pagamentos: cobrar e consultar só a cobrança de consultas em que se é parte."""

from unittest import mock

from django.test import override_settings

from apps.core.testing import AccessControlTestCase
from apps.payments.models import Payment


def charge_url(appointment) -> str:
    return f"/api/v1/appointments/{appointment.pk}/charge/"


@override_settings(ASAAS_GATEWAY="mock")
class ChargeAccessTests(AccessControlTestCase):
    def test_third_party_charge_is_404_and_never_reaches_gateway(self):
        self.login(self.pat_a_user)
        with mock.patch("apps.payments.views.get_gateway") as get_gateway:
            response = self.client.post(charge_url(self.appt_b), {}, format="json")
        self.assert_denied(response, 404)
        get_gateway.assert_not_called()
        self.assertFalse(Payment.objects.exists())

    def test_patient_charges_own_appointment(self):
        self.login(self.pat_a_user)
        response = self.client.post(charge_url(self.appt_a), {}, format="json")
        self.assertEqual(response.status_code, 201, response.content)

    def test_professional_charges_own_appointment(self):
        self.login(self.prof_a_user)
        response = self.client.post(charge_url(self.appt_a), {}, format="json")
        self.assertEqual(response.status_code, 201, response.content)

    def test_user_without_profile_cannot_charge(self):
        self.login(self.outsider)
        self.assert_denied(self.client.post(charge_url(self.appt_a), {}, format="json"), 404)


@override_settings(ASAAS_GATEWAY="mock")
class PaymentReadAccessTests(AccessControlTestCase):
    def setUp(self):
        super().setUp()
        # Admin gera as duas cobranças; depois cada perfil tenta ler.
        for appointment in (self.appt_a, self.appt_b):
            self.assertEqual(
                self.client.post(charge_url(appointment), {}, format="json").status_code, 201
            )
        self.payment_b = Payment.objects.get(appointment=self.appt_b)

    def test_list_is_scoped(self):
        self.login(self.pat_a_user)
        rows = self.client.get("/api/v1/payments/").json()["results"]
        self.assertEqual([row["appointment"] for row in rows], [str(self.appt_a.pk)])

    def test_cannot_read_other_payment(self):
        for user in (self.pat_a_user, self.prof_a_user):
            self.login(user)
            self.assert_denied(self.client.get(f"/api/v1/payments/{self.payment_b.pk}/"), 404)

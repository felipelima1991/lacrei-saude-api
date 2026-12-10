from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.test import override_settings
from django.utils import timezone

from apps.appointments.models import Appointment
from apps.core.testing import AuthenticatedAPITestCase, make_appointment, make_professional
from apps.payments.models import Payment
from apps.payments.services.asaas_service import MockAsaasGateway, PaymentGatewayError


def charge_url(appointment) -> str:
    return f"/api/v1/appointments/{appointment.pk}/charge/"


class FailingGateway(MockAsaasGateway):
    """Cria o cliente mas falha na cobrança (o pior momento para falhar)."""

    def create_charge(self, charge):
        raise PaymentGatewayError("indisponível", retryable=True)


@override_settings(ASAAS_GATEWAY="mock", ASAAS_PLATFORM_FEE_PERCENT="10.00")
class ChargeEndpointTests(AuthenticatedAPITestCase):
    def setUp(self):
        super().setUp()
        self.gateway = MockAsaasGateway()
        patcher = mock.patch("apps.payments.views.get_gateway", return_value=self.gateway)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.appointment = make_appointment(price=Decimal("199.99"))

    def test_creates_charge_with_split(self):
        response = self.client.post(charge_url(self.appointment), {}, format="json")
        self.assertEqual(response.status_code, 201, response.content)
        body = response.json()
        self.assertEqual(body["status"], "awaiting_payment")
        self.assertEqual(body["billing_type"], "PIX")
        self.assertEqual(body["value"], "199.99")
        self.assertEqual(body["due_date"], timezone.localdate().isoformat())
        self.assertEqual(
            {
                k: body["split"][k]
                for k in [
                    "platform_fee_percent",
                    "professional_percent",
                    "professional_wallet_id",
                    "estimated_professional_amount",
                    "estimated_platform_amount",
                ]
            },
            {
                "platform_fee_percent": "10.00",
                "professional_percent": "90.00",
                "professional_wallet_id": self.appointment.professional.asaas_wallet_id,
                "estimated_professional_amount": "179.99",
                "estimated_platform_amount": "20.00",
            },
        )

    def test_sends_split_and_external_reference_to_gateway(self):
        self.client.post(charge_url(self.appointment), {"billing_type": "BOLETO"}, format="json")
        _, charge = self.gateway.calls[-1]
        self.assertEqual(charge.billing_type, "BOLETO")
        self.assertEqual(charge.external_reference, str(self.appointment.pk))
        self.assertEqual(charge.split[0].wallet_id, self.appointment.professional.asaas_wallet_id)
        self.assertEqual(charge.split[0].percent, Decimal("90.00"))

    def test_second_call_is_idempotent(self):
        first = self.client.post(charge_url(self.appointment), {}, format="json")
        second = self.client.post(charge_url(self.appointment), {}, format="json")
        self.assertEqual((first.status_code, second.status_code), (201, 200))
        self.assertEqual(first.json()["id"], second.json()["id"])
        self.assertEqual(Payment.objects.count(), 1)
        self.assertEqual(sum(1 for name, _ in self.gateway.calls if name == "create_charge"), 1)

    def test_customer_is_created_once_per_patient(self):
        other = make_appointment(patient=self.appointment.patient)
        self.client.post(charge_url(self.appointment), {}, format="json")
        self.client.post(charge_url(other), {}, format="json")
        customers = [c for name, c in self.gateway.calls if name == "create_customer"]
        self.assertEqual(len(customers), 1)
        self.assertEqual(customers[0].cpf, self.appointment.patient.cpf)
        self.appointment.patient.refresh_from_db()
        self.assertTrue(self.appointment.patient.asaas_customer_id.startswith("cus_mock_"))

    @override_settings(ASAAS_PLATFORM_FEE_PERCENT="15.00")
    def test_fee_snapshot_is_not_rewritten_by_later_config_change(self):
        response = self.client.post(charge_url(self.appointment), {}, format="json")
        payment_id = response.json()["id"]
        with override_settings(ASAAS_PLATFORM_FEE_PERCENT="30.00"):
            body = self.client.get(f"/api/v1/payments/{payment_id}/").json()
        self.assertEqual(body["split"]["platform_fee_percent"], "15.00")

    def test_custom_due_date(self):
        due = (timezone.localdate() + timedelta(days=5)).isoformat()
        response = self.client.post(charge_url(self.appointment), {"due_date": due}, format="json")
        self.assertEqual(response.json()["due_date"], due)


@override_settings(ASAAS_GATEWAY="mock")
class ChargeRejectionTests(AuthenticatedAPITestCase):
    def test_not_chargeable_cases_return_422(self):
        cases = {
            "free_appointment": make_appointment(price=Decimal("0")),
            "appointment_not_scheduled": make_appointment(status=Appointment.Status.CANCELLED),
            "professional_without_wallet": make_appointment(
                professional=make_professional(asaas_wallet_id="")
            ),
        }
        for code, appointment in cases.items():
            with self.subTest(code=code):
                response = self.client.post(charge_url(appointment), {}, format="json")
                self.assert_error(response, 422, code)
        self.assertEqual(Payment.objects.count(), 0)

    def test_past_due_date_returns_422(self):
        past = (timezone.localdate() - timedelta(days=1)).isoformat()
        response = self.client.post(
            charge_url(make_appointment()), {"due_date": past}, format="json"
        )
        self.assert_error(response, 422, "invalid_due_date")

    def test_invalid_billing_type_returns_400(self):
        response = self.client.post(
            charge_url(make_appointment()), {"billing_type": "BITCOIN"}, format="json"
        )
        self.assertIn("billing_type", self.assert_error(response, 400)["details"])

    def test_unknown_appointment_returns_404(self):
        response = self.client.post(
            "/api/v1/appointments/00000000-0000-0000-0000-000000000000/charge/", {}, format="json"
        )
        self.assert_error(response, 404, "not_found")

    def test_requires_authentication(self):
        self.client.credentials()
        response = self.client.post(charge_url(make_appointment()), {}, format="json")
        self.assert_error(response, 401)

    def test_gateway_failure_returns_502_and_keeps_payment_pending(self):
        """Timeout/5xx é ambíguo: a cobrança fica pendente (não some num rollback), com o
        lease liberado para que repetir a requisição seja possível na hora."""
        appointment = make_appointment()
        with mock.patch("apps.payments.views.get_gateway", return_value=FailingGateway()):
            response = self.client.post(charge_url(appointment), {}, format="json")
        self.assert_error(response, 502, "payment_gateway_error")
        payment = Payment.objects.get(appointment=appointment)
        self.assertEqual(payment.status, Payment.Status.PENDING_GATEWAY)
        self.assertIsNone(payment.external_id)
        self.assertIsNone(payment.gateway_lease_until)
        self.assertEqual(payment.last_error, "gateway_unavailable")
        # O cliente criado no provedor fica gravado: a próxima tentativa não cria outro.
        appointment.patient.refresh_from_db()
        self.assertTrue(appointment.patient.asaas_customer_id.startswith("cus_mock_"))

    def test_appointment_with_payment_cannot_be_deleted(self):
        appointment = make_appointment()
        self.client.post(charge_url(appointment), {}, format="json")
        response = self.client.delete(f"/api/v1/appointments/{appointment.pk}/")
        self.assert_error(response, 409, "conflict")


class PaymentReadTests(AuthenticatedAPITestCase):
    def test_list_and_filter_by_status(self):
        self.client.post(charge_url(make_appointment()), {}, format="json")
        self.assertEqual(self.client.get("/api/v1/payments/").json()["count"], 1)
        self.assertEqual(
            self.client.get("/api/v1/payments/", {"status": "received"}).json()["count"], 0
        )

    def test_payments_are_read_only(self):
        response = self.client.post("/api/v1/payments/", {}, format="json")
        self.assert_error(response, 405, "method_not_allowed")

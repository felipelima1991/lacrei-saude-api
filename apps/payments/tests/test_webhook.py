from django.test import override_settings
from rest_framework.test import APITestCase

from apps.core.testing import make_appointment
from apps.payments.models import Payment, WebhookEvent
from apps.payments.services.asaas_service import MockAsaasGateway
from apps.payments.services.payment_service import PaymentService

URL = "/api/v1/webhooks/asaas/"
TOKEN = "whk-token-de-teste-123"


@override_settings(ASAAS_WEBHOOK_TOKEN=TOKEN)
class AsaasWebhookTests(APITestCase):
    def setUp(self):
        self.payment = (
            PaymentService(MockAsaasGateway())
            .charge_appointment(make_appointment().pk, billing_type="PIX")
            .payment
        )

    def send(
        self,
        event: str,
        event_id: str | None = "evt_1",
        token: str | None = TOKEN,
        external_id: str | None = None,
    ):
        body = {"event": event, "payment": {"id": external_id or self.payment.external_id}}
        if event_id is not None:
            body["id"] = event_id
        headers = {"HTTP_ASAAS_ACCESS_TOKEN": token} if token is not None else {}
        return self.client.post(URL, body, format="json", **headers)

    def status(self) -> str:
        self.payment.refresh_from_db()
        return self.payment.status

    # --- autenticação ---------------------------------------------------------
    def test_missing_token_returns_401(self):
        response = self.send("PAYMENT_RECEIVED", token=None)
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"]["code"], "authentication_failed")
        self.assertEqual(self.status(), "awaiting_payment")

    def test_regression_wrong_token_returns_401_not_403(self):
        # Bug encontrado na Fase 3: respondia 403 com code "authentication_failed".
        response = self.send("PAYMENT_RECEIVED", token="errado")
        self.assertEqual(response.status_code, 401)
        self.assertIn("WWW-Authenticate", response)

    @override_settings(ASAAS_WEBHOOK_TOKEN="")
    def test_fails_closed_when_token_is_not_configured(self):
        response = self.send("PAYMENT_RECEIVED", token="")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(self.status(), "awaiting_payment")

    def test_does_not_require_jwt(self):
        self.assertEqual(self.send("PAYMENT_RECEIVED").status_code, 200)

    # --- processamento ----------------------------------------------------------
    def test_received_event_updates_status(self):
        response = self.send("PAYMENT_RECEIVED")
        self.assertEqual(response.json(), {"result": "applied"})
        self.assertEqual(self.status(), "received")

    def test_all_mapped_events(self):
        expected = {
            "PAYMENT_OVERDUE": "overdue",
            "PAYMENT_CONFIRMED": "confirmed",
            "PAYMENT_RECEIVED": "received",
            "PAYMENT_REFUNDED": "refunded",
        }
        for i, (event, status) in enumerate(expected.items()):
            with self.subTest(event=event):
                self.send(event, event_id=f"evt_{i}")
                self.assertEqual(self.status(), status)

    def test_deleted_event_cancels(self):
        self.send("PAYMENT_DELETED")
        self.assertEqual(self.status(), "cancelled")

    def test_duplicate_event_is_ignored(self):
        self.send("PAYMENT_CONFIRMED", event_id="evt_x")
        response = self.send("PAYMENT_CONFIRMED", event_id="evt_x")
        self.assertEqual(response.json(), {"result": "duplicate"})
        self.assertEqual(WebhookEvent.objects.count(), 1)

    def test_event_without_id_is_deduplicated_by_type_and_payment(self):
        self.send("PAYMENT_RECEIVED", event_id=None)
        response = self.send("PAYMENT_RECEIVED", event_id=None)
        self.assertEqual(response.json(), {"result": "duplicate"})

    def test_out_of_order_event_does_not_regress_status(self):
        self.send("PAYMENT_RECEIVED", event_id="evt_1")
        response = self.send("PAYMENT_OVERDUE", event_id="evt_2")
        self.assertEqual(response.json(), {"result": "stale"})
        self.assertEqual(self.status(), "received")

    def test_unknown_payment_returns_200(self):
        # Responder erro faria o Asaas reenviar o evento indefinidamente.
        response = self.send("PAYMENT_RECEIVED", external_id="pay_inexistente")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"result": "unknown_payment"})

    def test_unhandled_event_type_is_ignored(self):
        response = self.send("CUSTOMER_UPDATED")
        self.assertEqual(response.json(), {"result": "ignored"})
        self.assertEqual(WebhookEvent.objects.count(), 0)

    def test_non_object_payload_returns_400(self):
        response = self.client.post(URL, [1, 2], format="json", HTTP_ASAAS_ACCESS_TOKEN=TOKEN)
        self.assertEqual(response.status_code, 400)

    def test_payment_model_str(self):
        self.assertIn(self.payment.external_id, str(self.payment))
        self.send("PAYMENT_RECEIVED")
        self.assertIn("PAYMENT_RECEIVED", str(WebhookEvent.objects.get()))
        self.assertEqual(Payment.objects.count(), 1)

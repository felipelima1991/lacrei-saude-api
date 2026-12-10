from collections import Counter
from unittest import mock

from django.test import TransactionTestCase, override_settings
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from apps.appointments.tests.test_concurrency import run_concurrently
from apps.core.testing import make_admin, make_appointment
from apps.payments.models import Payment
from apps.payments.services.asaas_service import MockAsaasGateway


@override_settings(ASAAS_GATEWAY="mock")
class ConcurrentChargeTests(TransactionTestCase):
    def test_simultaneous_charges_hit_the_gateway_only_once(self):
        token = str(RefreshToken.for_user(make_admin()).access_token)
        appointment = make_appointment()
        gateway = MockAsaasGateway()  # compartilhado: conta as chamadas de todas as threads

        def charge():
            client = APIClient()
            client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
            response = client.post(
                f"/api/v1/appointments/{appointment.pk}/charge/", {}, format="json"
            )
            return response.status_code, response.json()["id"]

        with mock.patch("apps.payments.views.get_gateway", return_value=gateway):
            results = run_concurrently(6, charge)

        statuses = Counter(status for status, _ in results)
        # Uma registra (201); as demais encontram a cobrança pronta (200) ou ainda sendo
        # registrada pela primeira (202), conforme o momento em que chegam.
        self.assertEqual(statuses[201], 1)
        self.assertEqual(statuses[200] + statuses[202], 5)
        self.assertEqual(len({payment_id for _, payment_id in results}), 1)
        self.assertEqual(Payment.objects.count(), 1)
        # O que importa de verdade: o provedor recebeu UMA cobrança, não seis.
        self.assertEqual(sum(1 for name, _ in gateway.calls if name == "create_charge"), 1)

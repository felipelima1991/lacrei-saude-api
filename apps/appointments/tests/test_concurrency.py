"""Corrida real entre requisições simultâneas.

APITestCase envolve cada teste numa transação, o que impede threads de verem os dados
umas das outras. TransactionTestCase usa commits reais, então as threads disputam o
banco como em produção. Requer PostgreSQL (constraint parcial + locks).
"""

import threading
from collections import Counter

from django.db import connection
from django.test import TransactionTestCase
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from apps.appointments.models import Appointment
from apps.core.testing import future, make_admin, make_patient, make_professional


def run_concurrently(n: int, fn) -> list:
    results, barrier = [], threading.Barrier(n)

    def worker():
        try:
            barrier.wait()
            results.append(fn())
        finally:
            connection.close()  # cada thread abre a própria conexão

    threads = [threading.Thread(target=worker) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    return results


class ConcurrentBookingTests(TransactionTestCase):
    def test_simultaneous_bookings_for_same_slot_create_exactly_one(self):
        token = str(RefreshToken.for_user(make_admin()).access_token)
        professional, patient = make_professional(), make_patient()
        payload = {
            "date": future().isoformat(),
            "professional": str(professional.pk),
            "patient": str(patient.pk),
            "price": "100.00",
        }

        def book():
            client = APIClient()
            client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
            return client.post("/api/v1/appointments/", payload, format="json").status_code

        statuses = Counter(run_concurrently(8, book))

        self.assertEqual(statuses[201], 1, statuses)
        # Os perdedores recebem 400 (checagem do serializer) ou 409 (constraint do banco),
        # dependendo de quando a corrida acontece; nunca 500 e nunca 2 agendamentos.
        self.assertEqual(statuses[400] + statuses[409], 7, statuses)
        self.assertEqual(Appointment.objects.count(), 1)

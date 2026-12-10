from unittest import mock

from django.db import OperationalError
from rest_framework.test import APITestCase

from apps.core.views import HealthCheckView


class HealthCheckTests(APITestCase):
    url = "/api/health/"

    @mock.patch.dict("os.environ", {"APP_VERSION": "sha-teste"})
    def test_is_public_and_reports_healthy(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(), {"status": "healthy", "database": "ok", "version": "sha-teste"}
        )

    def test_database_down_returns_503_json(self):
        with (
            mock.patch("apps.core.views.connection.cursor", side_effect=OperationalError),
            self.assertLogs("apps.core.views", level="ERROR") as logs,
        ):
            response = self.client.get(self.url)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"status": "unhealthy", "database": "unavailable"})
        self.assertIn("healthcheck_database_unavailable", logs.output[0])

    def test_regression_view_is_excluded_from_atomic_requests(self):
        # Bug encontrado na Fase 1: com ATOMIC_REQUESTS a transação era aberta ANTES da
        # view; com o banco fora, o erro escapava do try/except e virava 500 em HTML.
        view = HealthCheckView.as_view()
        self.assertIn("default", getattr(view, "_non_atomic_requests", set()))

    def test_sends_security_headers(self):
        response = self.client.get(self.url)
        self.assertEqual(response["X-Frame-Options"], "DENY")
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        self.assertEqual(response["Referrer-Policy"], "same-origin")

import json

from django.test import SimpleTestCase

from apps.core.middleware import REQUEST_ID_HEADER, _anonymize_ip
from apps.core.testing import AuthenticatedAPITestCase, make_professional


class AccessLogTests(AuthenticatedAPITestCase):
    def _records(self, logs):
        return [r for r in logs.records if r.name == "apps.access"]

    def test_successful_request_is_logged_once_with_metadata(self):
        with self.assertLogs("apps.access", level="INFO") as logs:
            self.client.get("/api/v1/professionals/")
        records = self._records(logs)
        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertEqual(record.getMessage(), "request")
        self.assertEqual(record.method, "GET")
        self.assertEqual(record.status_code, 200)
        self.assertEqual(record.user_id, str(self.user.pk))
        self.assertIsInstance(record.duration_ms, float)

    def test_auth_failure_is_logged_as_warning(self):
        self.client.credentials()
        with self.assertLogs("apps.access", level="WARNING") as logs:
            self.client.get("/api/v1/professionals/")
        record = self._records(logs)[0]
        self.assertEqual(record.getMessage(), "auth_failure")
        self.assertEqual(record.status_code, 401)
        self.assertIsNone(record.user_id)

    def test_client_error_is_logged_as_warning(self):
        with self.assertLogs("apps.access", level="WARNING") as logs:
            self.client.get("/api/v1/professionals/nao-e-uuid/")
        self.assertEqual(self._records(logs)[0].getMessage(), "request_client_error")

    def test_log_never_contains_body_query_string_or_token(self):
        professional = make_professional(contact="segredo@lacrei.test")
        with self.assertLogs("apps", level="INFO") as logs:
            self.client.post(
                "/api/v1/patients/",
                {"social_name": "Pessoa", "cpf": "529.982.247-25", "email": "p@lacrei.test"},
                format="json",
            )
            self.client.get(f"/api/v1/professionals/{professional.pk}/?social_name=Pessoa")
        dump = json.dumps([vars(r) for r in logs.records], default=str)
        for secret in [
            "52998224725",
            "529.982",
            "p@lacrei.test",
            "segredo@",
            "social_name=",
            "Bearer",
            "eyJ",
        ]:
            self.assertNotIn(secret, dump)

    def test_regression_4xx_is_not_logged_again_by_django_request(self):
        # Bug encontrado na Fase 2: cada 4xx saía 2-3 vezes (middleware, django.request,
        # gunicorn). A configuração de produção restringe os loggers do Django a ERROR.
        # (Checa a config base: nos testes todos os loggers estão em CRITICAL.)
        from config.settings import base  # noqa: PLC0415

        for logger in ["django.request", "django.server"]:
            with self.subTest(logger=logger):
                self.assertEqual(base.LOGGING["loggers"][logger]["level"], "ERROR")


class RequestIdTests(AuthenticatedAPITestCase):
    def test_generates_request_id_when_absent(self):
        response = self.client.get("/api/health/")
        self.assertRegex(response[REQUEST_ID_HEADER], r"^[0-9a-f]{32}$")

    def test_reuses_safe_incoming_request_id(self):
        response = self.client.get("/api/health/", HTTP_X_REQUEST_ID="abc-123-def-456")
        self.assertEqual(response[REQUEST_ID_HEADER], "abc-123-def-456")

    def test_rejects_unsafe_incoming_request_id(self):
        # Valores arbitrários permitiriam injetar texto nos logs (log injection).
        response = self.client.get("/api/health/", HTTP_X_REQUEST_ID='x"\n{"level":"CRITICAL"}')
        self.assertRegex(response[REQUEST_ID_HEADER], r"^[0-9a-f]{32}$")


class AnonymizeIpTests(SimpleTestCase):
    def test_ipv4_keeps_only_network(self):
        self.assertEqual(_anonymize_ip("200.150.10.42"), "200.150.10.0")

    def test_ipv6_keeps_only_prefix(self):
        self.assertEqual(_anonymize_ip("2001:db8::1"), "2001::")

    def test_missing_ip(self):
        self.assertIsNone(_anonymize_ip(None))

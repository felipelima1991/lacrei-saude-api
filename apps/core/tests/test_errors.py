"""Formato único de erro: DRF, Django puro e exceções de banco."""

from unittest import mock

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError
from django.db.models import ProtectedError
from django.http import Http404
from django.test import RequestFactory, SimpleTestCase
from rest_framework import exceptions

from apps.core import handlers
from apps.core.exceptions import api_exception_handler
from apps.core.testing import AuthenticatedAPITestCase


class ExceptionHandlerUnitTests(SimpleTestCase):
    def _handle(self, exc):
        with mock.patch("apps.core.exceptions.set_rollback"):
            return api_exception_handler(exc, {})

    def test_protected_error_becomes_409(self):
        response = self._handle(ProtectedError("x", set()))
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data["error"]["code"], "conflict")

    def test_integrity_error_becomes_409(self):
        response = self._handle(IntegrityError("duplicate key"))
        self.assertEqual(response.status_code, 409)
        # A mensagem do banco (que pode citar valores) não é exposta ao cliente.
        self.assertNotIn("duplicate key", response.data["error"]["message"])

    def test_django_validation_error_with_dict_becomes_400(self):
        response = self._handle(ValidationError({"date": ["inválida"]}))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["error"]["details"], {"date": ["inválida"]})

    def test_django_validation_error_with_list_becomes_400(self):
        response = self._handle(ValidationError(["erro geral"]))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["error"]["details"], ["erro geral"])

    def test_regression_http404_has_code_and_message(self):
        # Bug encontrado na Fase 2: 404 saía com code "error" e mensagem vazia.
        response = self._handle(Http404())
        self.assertEqual(response.data["error"]["code"], "not_found")
        self.assertTrue(response.data["error"]["message"])

    def test_django_permission_denied_becomes_403(self):
        response = self._handle(PermissionDenied())
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data["error"]["code"], "permission_denied")

    def test_unexpected_exception_is_left_for_handler500(self):
        self.assertIsNone(self._handle(RuntimeError("boom")))

    def test_throttled_keeps_429(self):
        response = self._handle(exceptions.Throttled(wait=10))
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.data["error"]["code"], "throttled")


class DjangoHandlersTests(SimpleTestCase):
    def setUp(self):
        self.request = RequestFactory().get("/qualquer")

    def test_all_handlers_return_json(self):
        cases = [
            (handlers.bad_request(self.request), 400, "bad_request"),
            (handlers.permission_denied(self.request), 403, "permission_denied"),
            (handlers.page_not_found(self.request), 404, "not_found"),
            (handlers.server_error(self.request), 500, "server_error"),
        ]
        for response, status, code in cases:
            with self.subTest(code=code):
                self.assertEqual(response.status_code, status)
                self.assertEqual(response["Content-Type"], "application/json")
                self.assertIn(f'"code": "{code}"', response.content.decode())


class ErrorFormatIntegrationTests(AuthenticatedAPITestCase):
    def test_unknown_route_outside_api_returns_json_404(self):
        error = self.assert_error(self.client.get("/rota/inexistente/"), 404, "not_found")
        self.assertEqual(error["message"], "Recurso não encontrado.")

    def test_non_uuid_id_returns_standard_404(self):
        self.assert_error(self.client.get("/api/v1/professionals/nao-e-uuid/"), 404, "not_found")

    def test_malformed_json_returns_400(self):
        response = self.client.post(
            "/api/v1/professionals/", data="{json quebrado", content_type="application/json"
        )
        self.assert_error(response, 400, "parse_error")

    def test_form_encoded_body_is_rejected_with_415(self):
        response = self.client.post("/api/v1/professionals/", {"social_name": "x"})
        self.assert_error(response, 415, "unsupported_media_type")

    def test_method_not_allowed_returns_405(self):
        self.assert_error(self.client.delete("/api/v1/professionals/"), 405, "method_not_allowed")

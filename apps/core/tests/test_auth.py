from unittest import mock

from django.core.cache import cache
from rest_framework.test import APITestCase
from rest_framework.throttling import ScopedRateThrottle

from apps.core.testing import TEST_PASSWORD, make_user

PROTECTED_ENDPOINTS = [
    ("get", "/api/v1/professionals/"),
    ("post", "/api/v1/professionals/"),
    ("get", "/api/v1/patients/"),
    ("get", "/api/v1/appointments/"),
    ("post", "/api/v1/appointments/"),
    ("get", "/api/v1/payments/"),
]


class JWTAuthTests(APITestCase):
    token_url = "/api/v1/auth/token/"

    @classmethod
    def setUpTestData(cls):
        cls.user = make_user("ana")

    def test_obtain_token_with_valid_credentials(self):
        response = self.client.post(
            self.token_url, {"username": "ana", "password": TEST_PASSWORD}, format="json"
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.json()), {"access", "refresh"})

    def test_invalid_credentials_return_standard_401(self):
        response = self.client.post(
            self.token_url, {"username": "ana", "password": "errada"}, format="json"
        )
        self.assertEqual(response.status_code, 401)
        self.assertIn("error", response.json())

    def test_access_token_grants_access(self):
        tokens = self.client.post(
            self.token_url, {"username": "ana", "password": TEST_PASSWORD}, format="json"
        ).json()
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}")
        self.assertEqual(self.client.get("/api/v1/professionals/").status_code, 200)

    def test_refresh_returns_new_access_and_rotates(self):
        tokens = self.client.post(
            self.token_url, {"username": "ana", "password": TEST_PASSWORD}, format="json"
        ).json()
        response = self.client.post(
            "/api/v1/auth/token/refresh/", {"refresh": tokens["refresh"]}, format="json"
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("access", response.json())
        self.assertIn("refresh", response.json())  # ROTATE_REFRESH_TOKENS

    def test_every_protected_endpoint_requires_authentication(self):
        for method, url in PROTECTED_ENDPOINTS:
            with self.subTest(method=method, url=url):
                response = getattr(self.client, method)(url, {}, format="json")
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.json()["error"]["code"], "not_authenticated")

    def test_malformed_token_is_rejected(self):
        self.client.credentials(HTTP_AUTHORIZATION="Bearer nao.e.jwt")
        response = self.client.get("/api/v1/professionals/")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"]["code"], "token_not_valid")

    def test_login_is_rate_limited(self):
        cache.clear()
        with mock.patch.object(ScopedRateThrottle, "THROTTLE_RATES", {"auth": "3/minute"}):
            statuses = [
                self.client.post(
                    self.token_url, {"username": "ana", "password": "x"}, format="json"
                ).status_code
                for _ in range(4)
            ]
        cache.clear()
        self.assertEqual(statuses, [401, 401, 401, 429])

"""Gateway HTTP do Asaas contra um servidor falso (httpx.MockTransport): sem rede real."""

import json
from datetime import date
from decimal import Decimal

import httpx
from django.test import SimpleTestCase, override_settings

from apps.payments.services.asaas_service import (
    AsaasHttpGateway,
    ChargeRequest,
    CustomerData,
    MockAsaasGateway,
    PaymentGatewayError,
    SplitRule,
    get_gateway,
)

CUSTOMER = CustomerData(
    name="Alex Souza", cpf="52998224725", email="alex@mail.com", external_reference="pat-1"
)
CHARGE = ChargeRequest(
    customer_id="cus_1",
    billing_type="PIX",
    value=Decimal("199.99"),
    due_date=date(2026, 12, 20),
    description="Consulta Psicologia",
    external_reference="apt-1",
    split=(SplitRule(wallet_id="wal-1", percent=Decimal("90.00")),),
)


class FakeAsaas:
    """Registra as requisições e devolve a resposta configurada."""

    def __init__(self, response: httpx.Response | Exception):
        self.response = response
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if isinstance(self.response, Exception):
            raise self.response
        return self.response

    def gateway(self) -> AsaasHttpGateway:
        client = httpx.Client(
            base_url="https://api-sandbox.asaas.com/v3",
            transport=httpx.MockTransport(self),
            headers={"access_token": "chave-teste"},
        )
        self.sleeps: list[float] = []
        return AsaasHttpGateway(
            base_url="ignorado", api_key="chave-teste", client=client, sleep=self.sleeps.append
        )

    def body(self, index: int = 0) -> dict:
        return json.loads(self.requests[index].content)


class AsaasHttpGatewayTests(SimpleTestCase):
    def test_create_customer_payload(self):
        fake = FakeAsaas(httpx.Response(200, json={"id": "cus_abc"}))
        self.assertEqual(fake.gateway().create_customer(CUSTOMER), "cus_abc")
        request = fake.requests[0]
        self.assertEqual(request.url.path, "/v3/customers")
        self.assertEqual(request.headers["access_token"], "chave-teste")
        self.assertEqual(
            fake.body(),
            {
                "name": "Alex Souza",
                "cpfCnpj": "52998224725",
                "email": "alex@mail.com",
                "externalReference": "pat-1",
                "notificationDisabled": True,
            },
        )

    def test_create_charge_payload_with_split(self):
        fake = FakeAsaas(
            httpx.Response(
                200, json={"id": "pay_1", "status": "PENDING", "invoiceUrl": "https://x/i/1"}
            )
        )
        result = fake.gateway().create_charge(CHARGE)
        self.assertEqual(result.external_id, "pay_1")
        self.assertEqual(result.invoice_url, "https://x/i/1")
        self.assertEqual(fake.requests[0].url.path, "/v3/payments")
        self.assertEqual(
            fake.body(),
            {
                "customer": "cus_1",
                "billingType": "PIX",
                "value": 199.99,
                "dueDate": "2026-12-20",
                "description": "Consulta Psicologia",
                "externalReference": "apt-1",
                "split": [{"walletId": "wal-1", "percentualValue": 90.0}],
            },
        )

    def test_regression_monetary_values_are_sent_as_json_numbers(self):
        # Bug encontrado na Fase 3: value/percentualValue iam como string ("199.99").
        fake = FakeAsaas(httpx.Response(200, json={"id": "pay_1"}))
        fake.gateway().create_charge(CHARGE)
        body = fake.body()
        self.assertIsInstance(body["value"], float)
        self.assertIsInstance(body["split"][0]["percentualValue"], float)

    def test_missing_optional_response_fields(self):
        fake = FakeAsaas(httpx.Response(200, json={"id": "pay_1"}))
        result = fake.gateway().create_charge(CHARGE)
        self.assertEqual((result.status, result.invoice_url), ("PENDING", ""))

    def test_4xx_raises_non_retryable_error_with_codes_only(self):
        fake = FakeAsaas(
            httpx.Response(
                400,
                json={"errors": [{"code": "invalid_cpfCnpj", "description": "CPF 529.982..."}]},
            )
        )
        with (
            self.assertLogs("apps.payments.services.asaas_service", "WARNING") as logs,
            self.assertRaises(PaymentGatewayError) as ctx,
        ):
            fake.gateway().create_customer(CUSTOMER)
        self.assertEqual(ctx.exception.codes, ("invalid_cpfCnpj",))
        self.assertFalse(ctx.exception.retryable)
        # O corpo de erro do provedor pode ecoar dado pessoal: nunca vai para o log.
        dump = str([vars(r) for r in logs.records])
        self.assertNotIn("529.982", dump)
        self.assertNotIn("52998224725", dump)
        self.assertIn("invalid_cpfCnpj", dump)

    def test_5xx_is_retryable(self):
        fake = FakeAsaas(httpx.Response(503, text="Service Unavailable"))
        with self.assertLogs("apps", "WARNING"), self.assertRaises(PaymentGatewayError) as ctx:
            fake.gateway().create_charge(CHARGE)
        self.assertTrue(ctx.exception.retryable)
        self.assertEqual(ctx.exception.codes, ())

    def test_timeout_is_retryable(self):
        fake = FakeAsaas(httpx.ReadTimeout("timeout"))
        with self.assertLogs("apps", "ERROR"), self.assertRaises(PaymentGatewayError) as ctx:
            fake.gateway().create_charge(CHARGE)
        self.assertTrue(ctx.exception.retryable)

    def test_connection_error_is_retryable(self):
        fake = FakeAsaas(httpx.ConnectError("recusado"))
        with self.assertLogs("apps", "ERROR"), self.assertRaises(PaymentGatewayError) as ctx:
            fake.gateway().create_customer(CUSTOMER)
        self.assertTrue(ctx.exception.retryable)

    def test_api_key_is_mandatory(self):
        with self.assertRaises(ValueError):
            AsaasHttpGateway(base_url="https://x", api_key="")

    def test_builds_own_client_with_auth_header(self):
        gateway = AsaasHttpGateway(base_url="https://api-sandbox.asaas.com/v3", api_key="k")
        self.assertEqual(gateway._client.headers["access_token"], "k")


class GatewayFactoryTests(SimpleTestCase):
    @override_settings(ASAAS_GATEWAY="mock")
    def test_mock_by_default(self):
        self.assertIsInstance(get_gateway(), MockAsaasGateway)

    @override_settings(ASAAS_GATEWAY="http", ASAAS_API_KEY="k", ASAAS_API_URL="https://x/v3")
    def test_http_when_configured(self):
        self.assertIsInstance(get_gateway(), AsaasHttpGateway)


class MockGatewayTests(SimpleTestCase):
    def test_records_calls_and_returns_fake_ids(self):
        gateway = MockAsaasGateway()
        self.assertTrue(gateway.create_customer(CUSTOMER).startswith("cus_mock_"))
        result = gateway.create_charge(CHARGE)
        self.assertTrue(result.external_id.startswith("pay_mock_"))
        self.assertIn(".invalid/", result.invoice_url)  # domínio reservado: nunca resolve
        self.assertEqual([name for name, _ in gateway.calls], ["create_customer", "create_charge"])


class FindChargeTests(SimpleTestCase):
    def test_finds_active_charge_by_external_reference(self):
        fake = FakeAsaas(
            httpx.Response(
                200,
                json={
                    "data": [
                        {"id": "pay_old", "deleted": True, "status": "PENDING"},
                        {"id": "pay_1", "status": "PENDING", "invoiceUrl": "https://i/1"},
                    ]
                },
            )
        )
        result = fake.gateway().find_charge("apt-1")
        self.assertEqual((result.external_id, result.invoice_url), ("pay_1", "https://i/1"))
        request = fake.requests[0]
        self.assertEqual(request.method, "GET")
        self.assertEqual(request.url.path, "/v3/payments")
        self.assertEqual(request.url.params["externalReference"], "apt-1")

    def test_returns_none_when_not_found(self):
        fake = FakeAsaas(httpx.Response(200, json={"data": []}))
        self.assertIsNone(fake.gateway().find_charge("apt-1"))

    def test_timeout_is_retryable_error(self):
        fake = FakeAsaas(httpx.ReadTimeout("lento"))
        with self.assertRaises(PaymentGatewayError) as ctx:
            fake.gateway().find_charge("apt-1")
        self.assertTrue(ctx.exception.retryable)

    def test_mock_finds_what_it_created(self):
        gateway = MockAsaasGateway()
        self.assertIsNone(gateway.find_charge("apt-1"))
        created = gateway.create_charge(CHARGE)
        self.assertEqual(gateway.find_charge("apt-1"), created)


class SequencedAsaas(FakeAsaas):
    """Devolve uma resposta diferente a cada chamada (a última se repete)."""

    def __init__(self, *responses):
        super().__init__(responses[0])
        self.responses = list(responses)

    def __call__(self, request):
        self.requests.append(request)
        response = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(response, Exception):
            raise response
        return response


OK_CHARGE = httpx.Response(200, json={"id": "pay_1", "status": "PENDING", "invoiceUrl": "u"})


class RetryPolicyTests(SimpleTestCase):
    """Sem chave de idempotência no Asaas: só repete o que não pode duplicar."""

    def test_get_retries_timeouts_and_5xx_with_backoff(self):
        fake = SequencedAsaas(
            httpx.ReadTimeout("lento"),
            httpx.Response(503, json={}),
            httpx.Response(200, json={"data": []}),
        )
        self.assertIsNone(fake.gateway().find_charge("apt-1"))
        self.assertEqual(len(fake.requests), 3)
        self.assertEqual(len(fake.sleeps), 2)
        self.assertLess(fake.sleeps[0], fake.sleeps[1])  # backoff exponencial

    def test_get_gives_up_after_max_retries(self):
        fake = SequencedAsaas(httpx.Response(502, json={}))
        with self.assertRaises(PaymentGatewayError) as ctx:
            fake.gateway().find_charge("apt-1")
        self.assertTrue(ctx.exception.retryable)
        self.assertEqual(len(fake.requests), 3)  # 1 + 2 repetições

    def test_post_is_not_repeated_after_read_timeout(self):
        fake = SequencedAsaas(httpx.ReadTimeout("lento"), OK_CHARGE)
        with self.assertRaises(PaymentGatewayError):
            fake.gateway().create_charge(CHARGE)
        self.assertEqual(len(fake.requests), 1)  # pode ter criado: não repete às cegas

    def test_post_is_not_repeated_after_5xx(self):
        fake = SequencedAsaas(httpx.Response(500, json={}), OK_CHARGE)
        with self.assertRaises(PaymentGatewayError):
            fake.gateway().create_charge(CHARGE)
        self.assertEqual(len(fake.requests), 1)

    def test_post_is_repeated_when_connection_never_opened(self):
        fake = SequencedAsaas(httpx.ConnectError("recusada"), OK_CHARGE)
        result = fake.gateway().create_charge(CHARGE)
        self.assertEqual(result.external_id, "pay_1")
        self.assertEqual(len(fake.requests), 2)

    def test_rate_limit_is_not_retried_immediately(self):
        fake = SequencedAsaas(httpx.Response(429, json={}), httpx.Response(200, json={"data": []}))
        with self.assertRaises(PaymentGatewayError) as ctx:
            fake.gateway().find_charge("apt-1")
        self.assertIn("rate_limited", ctx.exception.codes)
        self.assertTrue(ctx.exception.retryable)
        self.assertEqual(len(fake.requests), 1)

    def test_invalid_api_key_is_flagged_and_not_retried(self):
        fake = SequencedAsaas(httpx.Response(401, json={}))
        with self.assertRaises(PaymentGatewayError) as ctx:
            fake.gateway().find_charge("apt-1")
        self.assertIn("invalid_api_key", ctx.exception.codes)
        self.assertEqual(ctx.exception.status_code, 401)
        self.assertFalse(ctx.exception.retryable)
        self.assertEqual(len(fake.requests), 1)

    def test_get_charge(self):
        fake = FakeAsaas(httpx.Response(200, json={"id": "pay_9", "status": "RECEIVED"}))
        result = fake.gateway().get_charge("pay_9")
        self.assertEqual((result.external_id, result.status), ("pay_9", "RECEIVED"))
        self.assertEqual(fake.requests[0].url.path, "/v3/payments/pay_9")

    @override_settings(
        ASAAS_GATEWAY="http",
        ASAAS_API_KEY="k",
        ASAAS_TIMEOUT_SECONDS=7.0,
        ASAAS_CONNECT_TIMEOUT_SECONDS=2.0,
        ASAAS_MAX_RETRIES=4,
    )
    def test_timeouts_and_retries_come_from_settings(self):
        gateway = get_gateway()
        self.assertEqual(gateway._client.timeout.read, 7.0)
        self.assertEqual(gateway._client.timeout.connect, 2.0)
        self.assertEqual(gateway._max_retries, 4)

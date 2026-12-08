import yaml
from rest_framework.test import APITestCase


class OpenAPIDocsTests(APITestCase):
    def _schema(self) -> dict:
        response = self.client.get("/api/schema/")
        self.assertEqual(response.status_code, 200)
        return yaml.safe_load(response.content)

    def test_docs_and_schema_are_public(self):
        for url in ["/api/schema/", "/api/docs/", "/api/redoc/"]:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_swagger_ui_does_not_load_assets_from_third_party_cdn(self):
        html = self.client.get("/api/docs/").content.decode()
        self.assertNotIn("cdn.jsdelivr.net", html)
        self.assertIn("drf_spectacular_sidecar", html)

    def test_every_operation_documents_standard_error_schema(self):
        schema = self._schema()
        self.assertIn("Error", schema["components"]["schemas"])
        delete_patient = schema["paths"]["/api/v1/patients/{id}/"]["delete"]["responses"]
        for code in ["401", "404", "409", "429"]:
            self.assertEqual(
                delete_patient[code]["content"]["application/json"]["schema"]["$ref"],
                "#/components/schemas/Error",
            )

    def test_unthrottled_routes_do_not_document_429(self):
        schema = self._schema()
        self.assertNotIn("429", schema["paths"]["/api/health/"]["get"]["responses"])

    def test_cpf_never_appears_in_any_response_schema(self):
        schema = self._schema()["components"]["schemas"]
        response_schemas = {n: s for n, s in schema.items() if not n.endswith("Request")}
        for name, component in response_schemas.items():
            with self.subTest(component=name):
                self.assertNotIn("cpf", component.get("properties", {}))
        self.assertIn("cpf", schema["PatientRequest"]["properties"])

    def test_webhook_is_documented_as_token_protected_not_anonymous(self):
        operation = self._schema()["paths"]["/api/v1/webhooks/asaas/"]["post"]
        self.assertEqual(operation["security"], [{"AsaasWebhookToken": []}])

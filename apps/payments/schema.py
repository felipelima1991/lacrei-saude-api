"""Ensina o drf-spectacular a documentar a autenticação do webhook do Asaas."""

from drf_spectacular.extensions import OpenApiAuthenticationExtension

from apps.payments.authentication import WEBHOOK_TOKEN_HEADER


class AsaasWebhookAuthenticationScheme(OpenApiAuthenticationExtension):
    target_class = "apps.payments.authentication.AsaasWebhookAuthentication"
    name = "AsaasWebhookToken"

    def get_security_definition(self, auto_schema):
        return {"type": "apiKey", "in": "header", "name": WEBHOOK_TOKEN_HEADER}

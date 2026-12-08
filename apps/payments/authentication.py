"""Autenticação do webhook do Asaas por token compartilhado."""

import hmac

from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from rest_framework import exceptions
from rest_framework.authentication import BaseAuthentication

# [Provável] header enviado pelo Asaas. É o NOME do header, não um segredo.
WEBHOOK_TOKEN_HEADER = "asaas-access-token"  # noqa: S105


class AsaasWebhookAuthentication(BaseAuthentication):
    """Valida o token do header em tempo constante (evita timing attack).

    Sem `ASAAS_WEBHOOK_TOKEN` configurado, recusa tudo (fail closed): um webhook aberto
    permitiria a qualquer pessoa marcar cobranças como pagas.
    """

    def authenticate(self, request):
        expected = settings.ASAAS_WEBHOOK_TOKEN
        received = request.headers.get(WEBHOOK_TOKEN_HEADER, "")
        if not expected or not hmac.compare_digest(received.encode(), expected.encode()):
            raise exceptions.AuthenticationFailed("Token do webhook inválido.")
        # Não há usuário humano: o "principal" é o próprio Asaas, identificado pelo token.
        return AnonymousUser(), "asaas-webhook"

    def authenticate_header(self, request) -> str:
        # Fazer o DRF responder 401 (e não 403) exige anunciar o esquema de autenticação.
        return f'{WEBHOOK_TOKEN_HEADER} realm="asaas-webhook"'

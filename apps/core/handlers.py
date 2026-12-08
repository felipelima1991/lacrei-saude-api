"""Handlers globais do Django para rotas fora do DRF, garantindo JSON também nelas."""

from django.http import JsonResponse

from apps.core.exceptions import error_payload


def _json(status: int, code: str, message: str) -> JsonResponse:
    return JsonResponse(error_payload(status, code, message), status=status)


def bad_request(request, exception=None):
    return _json(400, "bad_request", "Requisição inválida.")


def permission_denied(request, exception=None):
    return _json(403, "permission_denied", "Acesso negado.")


def page_not_found(request, exception=None):
    return _json(404, "not_found", "Recurso não encontrado.")


def server_error(request):
    return _json(500, "server_error", "Erro interno. Tente novamente mais tarde.")

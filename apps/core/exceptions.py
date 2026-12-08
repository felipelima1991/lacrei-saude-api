"""Formato único de erro para 100% das respostas de falha.

{
  "error": {
    "status_code": 400,
    "code": "validation_error",
    "message": "Dados inválidos.",
    "details": {"campo": ["mensagem"]}
  }
}
"""

from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from django.db.models import ProtectedError
from django.http import Http404
from rest_framework import exceptions, status
from rest_framework.response import Response
from rest_framework.views import exception_handler, set_rollback


class ConflictError(exceptions.APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "O recurso está em conflito com o estado atual."
    default_code = "conflict"


def error_payload(status_code: int, code: str, message: str, details=None) -> dict:
    return {
        "error": {
            "status_code": status_code,
            "code": code,
            "message": message,
            "details": details if details is not None else {},
        }
    }


def _translate(exc: Exception) -> Exception:
    """Converte exceções do Django/banco em exceções DRF tratáveis."""
    if isinstance(exc, ProtectedError):
        return ConflictError("Recurso possui registros vinculados e não pode ser removido.")
    if isinstance(exc, IntegrityError):
        return ConflictError("Operação viola uma restrição de integridade.")
    if isinstance(exc, DjangoValidationError):
        detail = exc.message_dict if hasattr(exc, "error_dict") else exc.messages
        return exceptions.ValidationError(detail=detail)
    if isinstance(exc, Http404):
        return exceptions.NotFound("Recurso não encontrado.")
    if isinstance(exc, DjangoPermissionDenied):
        return exceptions.PermissionDenied()
    return exc


def api_exception_handler(exc: Exception, context: dict) -> Response | None:
    exc = _translate(exc)
    response = exception_handler(exc, context)

    if response is None:
        # Exceção não prevista: deixa o Django registrar (django.request) e responder 500
        # via handler500 em JSON. Não expomos stacktrace ao cliente.
        return None

    set_rollback()

    if isinstance(exc, exceptions.ValidationError):
        code, message, details = "validation_error", "Dados inválidos.", response.data
    else:
        detail = getattr(exc, "detail", "")
        code = getattr(detail, "code", None) or getattr(exc, "default_code", "error")
        message, details = str(detail), {}

    response.data = error_payload(response.status_code, str(code), message, details)
    return response

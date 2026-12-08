"""Log de acesso estruturado, com correlação por request_id.

LGPD: registramos apenas metadados técnicos. Nunca corpo da requisição/resposta, query
string, headers de autenticação, IP completo nem dados do usuário além do seu ID interno.
"""

import logging
import re
import time
import uuid

logger = logging.getLogger("apps.access")

REQUEST_ID_HEADER = "X-Request-ID"
_SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9\-]{8,64}$")
_AUTH_FAILURE_STATUSES = {401, 403}


def _anonymize_ip(ip: str | None) -> str | None:
    """Mantém só a rede (/24 em IPv4) — útil para detectar abuso sem identificar o titular."""
    if not ip:
        return None
    if "." in ip:
        return ".".join(ip.split(".")[:3]) + ".0"
    return ip.split(":")[0] + "::"


class RequestLoggingMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        incoming = request.headers.get(REQUEST_ID_HEADER, "")
        # Reaproveita o ID do proxy apenas se for seguro (evita log injection).
        request_id = incoming if _SAFE_REQUEST_ID.match(incoming) else uuid.uuid4().hex
        request.request_id = request_id

        started = time.perf_counter()
        response = self.get_response(request)
        duration_ms = round((time.perf_counter() - started) * 1000, 2)

        response[REQUEST_ID_HEADER] = request_id
        self._log(request, response, request_id, duration_ms)
        return response

    @staticmethod
    def _log(request, response, request_id: str, duration_ms: float) -> None:
        status = response.status_code
        user = getattr(request, "user", None)
        extra = {
            "request_id": request_id,
            "method": request.method,
            "path": request.path,  # sem query string
            "status_code": status,
            "duration_ms": duration_ms,
            "user_id": str(user.pk) if user is not None and user.is_authenticated else None,
            "client_ip": _anonymize_ip(request.META.get("REMOTE_ADDR")),
        }
        if status in _AUTH_FAILURE_STATUSES:
            logger.warning("auth_failure", extra=extra)
        elif status >= 500:  # noqa: PLR2004
            logger.error("request_error", extra=extra)
        elif status >= 400:  # noqa: PLR2004
            logger.warning("request_client_error", extra=extra)
        else:
            logger.info("request", extra=extra)

"""Pós-processamento do schema OpenAPI: documenta o formato de erro único em todas as rotas.

Evita repetir `responses={401: ..., 404: ...}` em cada view (DRY) e garante que a
documentação nunca divirja do que `apps.core.exceptions` realmente devolve.
"""

ERROR_SCHEMA = {
    "type": "object",
    "required": ["error"],
    "properties": {
        "error": {
            "type": "object",
            "required": ["status_code", "code", "message", "details"],
            "properties": {
                "status_code": {"type": "integer", "example": 400},
                "code": {"type": "string", "example": "validation_error"},
                "message": {"type": "string", "example": "Dados inválidos."},
                "details": {
                    "type": "object",
                    "additionalProperties": True,
                    "example": {"date": ["A consulta deve ser agendada para uma data futura."]},
                },
            },
        }
    },
}

_REF = {"$ref": "#/components/schemas/Error"}
_DESCRIPTIONS = {
    "400": "Dados inválidos",
    "401": "Não autenticado ou token inválido",
    "404": "Recurso não encontrado",
    "409": "Conflito de integridade (ex.: registros vinculados)",
    "429": "Limite de requisições excedido",
}
_WRITE_METHODS = {"post", "put", "patch"}
# Rotas sem rate limit (chamadas por infraestrutura: ALB e Asaas).
_UNTHROTTLED_PATHS = {"/api/health/", "/api/v1/webhooks/asaas/"}


def _error_response(code: str) -> dict:
    return {"description": _DESCRIPTIONS[code], "content": {"application/json": {"schema": _REF}}}


def add_standard_error_responses(result, generator, request, public):
    result.setdefault("components", {}).setdefault("schemas", {})["Error"] = ERROR_SCHEMA

    for path, operations in result.get("paths", {}).items():
        for method, operation in operations.items():
            responses = operation.setdefault("responses", {})
            needed = [] if path in _UNTHROTTLED_PATHS else ["429"]
            if method in _WRITE_METHODS:
                needed.append("400")
            # Operação protegida = tem algum esquema de segurança além do anônimo ({}).
            if any(scheme for scheme in operation.get("security", [])):
                needed.append("401")
            if "{" in path:
                needed.append("404")
            if method == "delete":
                needed.append("409")
            for code in needed:
                responses.setdefault(code, _error_response(code))
    return result

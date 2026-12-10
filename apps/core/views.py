"""Healthcheck público usado pelo Docker, ALB e pelo rollback automatizado do CI/CD."""

import logging
import os

from django.db import DatabaseError, connection, transaction
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

logger = logging.getLogger(__name__)

_HEALTH_SCHEMA = inline_serializer(
    name="HealthCheck",
    fields={
        "status": serializers.CharField(),
        "database": serializers.CharField(),
        "version": serializers.CharField(required=False, help_text="SHA do commit da imagem"),
    },
)


class HealthCheckView(APIView):
    """Liveness + readiness: confirma que a aplicação responde e o banco está acessível."""

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = []

    @classmethod
    def as_view(cls, **initkwargs):
        # ATOMIC_REQUESTS abre uma transação ANTES da view; com o banco fora do ar a falha
        # escaparia do try/except abaixo e viraria um 500 genérico em vez de 503 em JSON.
        return transaction.non_atomic_requests(super().as_view(**initkwargs))

    @extend_schema(
        tags=["health"],
        summary="Healthcheck da aplicação e do banco",
        responses={
            (200, "application/json"): _HEALTH_SCHEMA,
            (503, "application/json"): _HEALTH_SCHEMA,
        },
    )
    def get(self, request: Request) -> Response:
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
        except DatabaseError:
            logger.exception("healthcheck_database_unavailable")
            return Response({"status": "unhealthy", "database": "unavailable"}, status=503)
        # A versão (SHA do commit, fixado no build) permite ao deploy confirmar que quem
        # responde é a versão nova, não uma task antiga ainda registrada no ALB.
        return Response(
            {"status": "healthy", "database": "ok", "version": os.environ.get("APP_VERSION", "")}
        )

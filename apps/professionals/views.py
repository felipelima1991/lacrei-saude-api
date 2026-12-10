from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response

from apps.appointments.filters import AppointmentFilter
from apps.appointments.models import Appointment
from apps.appointments.serializers import AppointmentListSerializer
from apps.core.permissions import AdminCreatesAndDeletes
from apps.professionals.filters import ProfessionalFilter
from apps.professionals.models import Professional
from apps.professionals.serializers import ProfessionalSerializer


@extend_schema_view(
    list=extend_schema(
        summary="Lista profissionais",
        description="Diretório visível a qualquer usuário autenticado (necessário para agendar). "
        "Carteira Asaas e conta vinculada só aparecem para o próprio profissional e o admin.",
    ),
    retrieve=extend_schema(summary="Detalha um profissional"),
    create=extend_schema(summary="Cadastra um profissional (admin)"),
    update=extend_schema(summary="Atualiza um profissional (o próprio ou admin)"),
    partial_update=extend_schema(
        summary="Atualiza parcialmente um profissional (o próprio ou admin)"
    ),
    destroy=extend_schema(
        summary="Remove um profissional (admin)",
        description="Retorna 409 se houver consultas vinculadas (histórico é preservado).",
    ),
)
@extend_schema(tags=["professionals"])
class ProfessionalViewSet(viewsets.ModelViewSet):
    queryset = Professional.objects.all()
    serializer_class = ProfessionalSerializer
    permission_classes = [IsAuthenticated, AdminCreatesAndDeletes]
    filterset_class = ProfessionalFilter
    ordering_fields = ["social_name", "profession", "created_at"]

    @extend_schema(
        summary="Lista as consultas de um profissional",
        description="Só as consultas que o usuário pode ver: o próprio profissional e o admin "
        "veem a agenda inteira; um paciente vê apenas as próprias consultas com ele.",
        responses=AppointmentListSerializer(many=True),
        parameters=[
            OpenApiParameter("status", str, enum=["scheduled", "completed", "cancelled"]),
            OpenApiParameter("date_after", str, description="ISO 8601"),
            OpenApiParameter("date_before", str, description="ISO 8601"),
        ],
    )
    @action(detail=True, methods=["get"], filter_backends=[])
    def appointments(self, request: Request, pk=None) -> Response:
        professional = self.get_object()  # 404 padronizado se não existir
        queryset = (
            Appointment.objects.visible_to(request.user)
            .filter(professional=professional)
            .select_related("professional", "patient")
            .order_by("date")
        )
        queryset = AppointmentFilter(request.query_params, queryset=queryset).qs
        page = self.paginate_queryset(queryset)
        serializer = AppointmentListSerializer(page, many=True)
        return self.get_paginated_response(serializer.data)

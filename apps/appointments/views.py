from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated

from apps.appointments.filters import AppointmentFilter
from apps.appointments.models import Appointment
from apps.appointments.serializers import AppointmentListSerializer, AppointmentSerializer
from apps.core.permissions import AppointmentPermission


@extend_schema_view(
    list=extend_schema(
        summary="Lista consultas (filtrável por professional_id)",
        description="Admin vê todas; profissional e paciente só as consultas em que são parte.",
    ),
    retrieve=extend_schema(summary="Detalha uma consulta (só as partes e o admin)"),
    create=extend_schema(
        summary="Agenda uma consulta",
        description="Admin agenda qualquer consulta; o paciente agenda para si (sem definir "
        "valor) e o profissional, na própria agenda, para pacientes que já atende.",
    ),
    update=extend_schema(
        summary="Atualiza uma consulta",
        description="Só o admin transfere a consulta para outra pessoa. Valor e status "
        "'realizada' são do profissional; o paciente pode remarcar, anotar e cancelar.",
    ),
    partial_update=extend_schema(summary="Atualiza parcialmente uma consulta"),
    destroy=extend_schema(
        summary="Remove uma consulta (admin)",
        description="As partes cancelam pelo status; a exclusão é reservada ao admin.",
    ),
)
@extend_schema(tags=["appointments"])
class AppointmentViewSet(viewsets.ModelViewSet):
    queryset = Appointment.objects.select_related("professional", "patient")
    filterset_class = AppointmentFilter
    ordering_fields = ["date", "created_at"]
    permission_classes = [IsAuthenticated, AppointmentPermission]

    def get_queryset(self):
        return Appointment.objects.visible_to(self.request.user).select_related(
            "professional", "patient"
        )

    def get_serializer_class(self):
        return AppointmentListSerializer if self.action == "list" else AppointmentSerializer

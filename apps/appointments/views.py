from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import viewsets

from apps.appointments.filters import AppointmentFilter
from apps.appointments.models import Appointment
from apps.appointments.serializers import AppointmentListSerializer, AppointmentSerializer


@extend_schema_view(
    list=extend_schema(summary="Lista consultas (filtrável por professional_id)"),
    retrieve=extend_schema(summary="Detalha uma consulta"),
    create=extend_schema(summary="Agenda uma consulta"),
    update=extend_schema(summary="Atualiza uma consulta"),
    partial_update=extend_schema(summary="Atualiza parcialmente uma consulta"),
    destroy=extend_schema(summary="Remove uma consulta"),
)
@extend_schema(tags=["appointments"])
class AppointmentViewSet(viewsets.ModelViewSet):
    queryset = Appointment.objects.select_related("professional", "patient")
    filterset_class = AppointmentFilter
    ordering_fields = ["date", "created_at"]

    def get_serializer_class(self):
        return AppointmentListSerializer if self.action == "list" else AppointmentSerializer

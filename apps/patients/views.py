import django_filters
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated

from apps.core.permissions import AdminCreatesAndDeletes
from apps.patients.models import Patient
from apps.patients.serializers import PatientListSerializer, PatientSerializer


class PatientFilter(django_filters.FilterSet):
    # Sem filtro por CPF de propósito: query string vai parar em logs de proxy/CDN.
    social_name = django_filters.CharFilter(lookup_expr="icontains")

    class Meta:
        model = Patient
        fields = ["social_name"]


@extend_schema_view(
    list=extend_schema(
        summary="Lista pacientes (sem CPF)",
        description="Admin vê todos; o paciente vê a si; o profissional vê quem tem consulta "
        "com ele, apenas com id e nome social.",
    ),
    retrieve=extend_schema(summary="Detalha um paciente (CPF mascarado)"),
    create=extend_schema(summary="Cadastra um paciente (admin)"),
    update=extend_schema(summary="Atualiza um paciente (o próprio ou admin; CPF imutável)"),
    partial_update=extend_schema(summary="Atualiza parcialmente um paciente (o próprio ou admin)"),
    destroy=extend_schema(
        summary="Remove um paciente (admin)",
        description="Retorna 409 se houver consultas vinculadas.",
    ),
)
@extend_schema(tags=["patients"])
class PatientViewSet(viewsets.ModelViewSet):
    queryset = Patient.objects.all()
    filterset_class = PatientFilter
    ordering_fields = ["social_name", "created_at"]
    permission_classes = [IsAuthenticated, AdminCreatesAndDeletes]

    def get_queryset(self):
        return Patient.objects.visible_to(self.request.user)

    def get_serializer_class(self):
        return PatientListSerializer if self.action == "list" else PatientSerializer

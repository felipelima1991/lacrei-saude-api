import django_filters
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import viewsets

from apps.patients.models import Patient
from apps.patients.serializers import PatientListSerializer, PatientSerializer


class PatientFilter(django_filters.FilterSet):
    # Sem filtro por CPF de propósito: query string vai parar em logs de proxy/CDN.
    social_name = django_filters.CharFilter(lookup_expr="icontains")

    class Meta:
        model = Patient
        fields = ["social_name"]


@extend_schema_view(
    list=extend_schema(summary="Lista pacientes (sem CPF)"),
    retrieve=extend_schema(summary="Detalha um paciente (CPF mascarado)"),
    create=extend_schema(summary="Cadastra um paciente"),
    update=extend_schema(summary="Atualiza um paciente (CPF imutável)"),
    partial_update=extend_schema(summary="Atualiza parcialmente um paciente"),
    destroy=extend_schema(
        summary="Remove um paciente",
        description="Retorna 409 se houver consultas vinculadas.",
    ),
)
@extend_schema(tags=["patients"])
class PatientViewSet(viewsets.ModelViewSet):
    queryset = Patient.objects.all()
    filterset_class = PatientFilter
    ordering_fields = ["social_name", "created_at"]

    def get_serializer_class(self):
        return PatientListSerializer if self.action == "list" else PatientSerializer

import django_filters
from drf_spectacular.utils import OpenApiResponse, extend_schema, extend_schema_view
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.permissions import IsAdminUser, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from apps.core.permissions import AdminCreatesAndDeletes
from apps.patients.models import Patient
from apps.patients.serializers import (
    CpfSearchSerializer,
    PatientListSerializer,
    PatientSerializer,
)


class CpfSearchThrottle(UserRateThrottle):
    """Limite próprio da busca por CPF (por usuário), separado do limite geral."""

    scope = "cpf_search"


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

    @extend_schema(
        summary="Busca um paciente pelo CPF (admin)",
        description="Busca exata pelo blind index (HMAC) do CPF, enviado no corpo para não "
        "aparecer em logs de URL. Responde o cadastro com o CPF mascarado, ou 404. Limitada "
        "por taxa (`cpf_search`) para dificultar a enumeração de CPFs.",
        request=CpfSearchSerializer,
        responses={
            200: PatientSerializer,
            404: OpenApiResponse(description="Nenhum paciente com este CPF."),
        },
    )
    @action(
        detail=False,
        methods=["post"],
        url_path="search-by-cpf",
        permission_classes=[IsAuthenticated, IsAdminUser],
        throttle_classes=[CpfSearchThrottle],
    )
    def search_by_cpf(self, request):
        query = CpfSearchSerializer(data=request.data)
        query.is_valid(raise_exception=True)
        patient = Patient.objects.with_cpf(query.validated_data["cpf"]).first()
        if patient is None:
            raise NotFound("Nenhum paciente com este CPF.")
        return Response(PatientSerializer(patient, context=self.get_serializer_context()).data)

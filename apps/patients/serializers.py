from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import exceptions, serializers
from rest_framework.validators import UniqueValidator

from apps.core.fields import SanitizedCharField
from apps.core.permissions import is_admin, owns, request_user
from apps.patients.models import Patient
from apps.patients.validators import normalize_cpf

# Campos que quem não é o próprio paciente nem admin (ex.: o profissional que o atende)
# deixa de receber: para agendar e atender basta o nome social.
THIRD_PARTY_FIELDS = ("id", "social_name")


class ProfileAwareRepresentationMixin:
    """Mascaramento por perfil: o próprio paciente e o admin veem e-mail e CPF mascarado;
    terceiros com acesso legítimo (o profissional dele) veem só a identificação mínima."""

    def to_representation(self, instance):
        data = super().to_representation(instance)
        user = request_user(self)
        if is_admin(user) or owns(user, instance):
            return data
        return {key: data[key] for key in THIRD_PARTY_FIELDS if key in data}


class PatientSerializer(ProfileAwareRepresentationMixin, serializers.ModelSerializer):
    """Detalhe e escrita. O CPF entra, mas nunca sai completo."""

    social_name = SanitizedCharField(max_length=150)
    cpf = serializers.CharField(write_only=True, required=False, max_length=14)
    cpf_masked = serializers.CharField(read_only=True)
    email = serializers.EmailField(max_length=254)
    user = serializers.PrimaryKeyRelatedField(
        queryset=get_user_model().objects.all(),
        required=False,
        allow_null=True,
        validators=[
            UniqueValidator(
                queryset=Patient.objects.all(),
                message="Este usuário já está vinculado a outro paciente.",
            )
        ],
        help_text="Conta de acesso vinculada. Só o admin define.",
    )

    class Meta:
        model = Patient
        fields = [
            "id",
            "social_name",
            "cpf",
            "cpf_masked",
            "email",
            "user",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate_user(self, value):
        if not is_admin(request_user(self)):
            raise exceptions.PermissionDenied("Só o admin pode vincular a conta de acesso.")
        return value

    def validate_email(self, value: str) -> str:
        return value.strip().lower()

    def validate_cpf(self, value: str) -> str:
        try:
            cpf = normalize_cpf(value)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.messages) from exc

        if self.instance is not None and cpf != self.instance.cpf:
            # Mudar o CPF dessincronizaria o cliente já criado no Asaas.
            raise serializers.ValidationError("O CPF não pode ser alterado após o cadastro.")

        # Unicidade pelo blind index (o CPF não existe em texto puro no banco). A constraint
        # UNIQUE em `cpf_hash` cobre a corrida entre duas requisições simultâneas (409).
        duplicates = Patient.objects.with_cpf(cpf)
        if self.instance is not None:
            duplicates = duplicates.exclude(pk=self.instance.pk)
        if duplicates.exists():
            raise serializers.ValidationError("Já existe um paciente com este CPF.")
        return cpf

    def validate(self, attrs):
        if self.instance is None and "cpf" not in attrs:
            raise serializers.ValidationError({"cpf": ["Este campo é obrigatório."]})
        return attrs


class PatientListSerializer(ProfileAwareRepresentationMixin, serializers.ModelSerializer):
    """Listagem: sem CPF, nem mascarado."""

    class Meta:
        model = Patient
        fields = ["id", "social_name", "email", "created_at", "updated_at"]
        read_only_fields = fields


class PatientSummarySerializer(serializers.ModelSerializer):
    """Embutido em consultas: só o necessário para identificar a pessoa."""

    class Meta:
        model = Patient
        fields = ["id", "social_name"]
        read_only_fields = fields


class CpfSearchSerializer(serializers.Serializer):
    """Corpo da busca por CPF. Vai no corpo (POST), nunca na URL: query string acaba em
    logs de ALB, CDN e proxies."""

    cpf = serializers.CharField(max_length=14, write_only=True)

    def validate_cpf(self, value: str) -> str:
        try:
            return normalize_cpf(value)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.messages) from exc

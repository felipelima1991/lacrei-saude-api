from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import exceptions, serializers
from rest_framework.validators import UniqueValidator

from apps.core.fields import SanitizedCharField
from apps.core.permissions import is_admin, owns, request_user
from apps.professionals.models import Professional
from apps.professionals.validators import normalize_contact


class ProfessionalSerializer(serializers.ModelSerializer):
    social_name = SanitizedCharField(max_length=150)
    profession = SanitizedCharField(max_length=100)
    address = SanitizedCharField(max_length=255)
    contact = serializers.CharField(max_length=254)
    asaas_wallet_id = serializers.RegexField(
        r"^[A-Za-z0-9\-]{1,64}$", required=False, allow_blank=True, max_length=64
    )
    user = serializers.PrimaryKeyRelatedField(
        queryset=get_user_model().objects.all(),
        required=False,
        allow_null=True,
        validators=[
            UniqueValidator(
                queryset=Professional.objects.all(),
                message="Este usuário já está vinculado a outro profissional.",
            )
        ],
        help_text="Conta de acesso vinculada. Só o admin define.",
    )

    # Dados que só o próprio profissional e o admin enxergam: a carteira é o destino do
    # dinheiro do split, e o vínculo de conta não interessa a quem consulta o diretório.
    PRIVATE_FIELDS = ("asaas_wallet_id", "user")

    class Meta:
        model = Professional
        fields = [
            "id",
            "social_name",
            "profession",
            "address",
            "contact",
            "asaas_wallet_id",
            "user",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate_user(self, value):
        if not is_admin(request_user(self)):
            raise exceptions.PermissionDenied("Só o admin pode vincular a conta de acesso.")
        return value

    def to_representation(self, instance):
        data = super().to_representation(instance)
        user = request_user(self)
        if not (is_admin(user) or owns(user, instance)):
            for field in self.PRIVATE_FIELDS:
                data.pop(field, None)
        return data

    def validate_contact(self, value: str) -> str:
        try:
            contact = normalize_contact(value)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.messages) from exc

        # Unicidade checada sobre o valor NORMALIZADO ("11 91234-5678" == "+5511912345678").
        unique = UniqueValidator(
            queryset=Professional.objects.all(),
            message="Já existe um profissional com este contato.",
        )
        unique.instance = self.instance
        unique(contact, self.fields["contact"])
        return contact


class ProfessionalSummarySerializer(serializers.ModelSerializer):
    """Representação reduzida, embutida em consultas (sem dados de contato)."""

    class Meta:
        model = Professional
        fields = ["id", "social_name", "profession"]

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers
from rest_framework.validators import UniqueValidator

from apps.core.fields import SanitizedCharField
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

    class Meta:
        model = Professional
        fields = [
            "id",
            "social_name",
            "profession",
            "address",
            "contact",
            "asaas_wallet_id",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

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

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers
from rest_framework.validators import UniqueValidator

from apps.core.fields import SanitizedCharField
from apps.patients.models import Patient
from apps.patients.validators import normalize_cpf


class PatientSerializer(serializers.ModelSerializer):
    """Detalhe e escrita. O CPF entra, mas nunca sai completo."""

    social_name = SanitizedCharField(max_length=150)
    cpf = serializers.CharField(write_only=True, required=False, max_length=14)
    cpf_masked = serializers.CharField(read_only=True)
    email = serializers.EmailField(max_length=254)

    class Meta:
        model = Patient
        fields = ["id", "social_name", "cpf", "cpf_masked", "email", "created_at", "updated_at"]
        read_only_fields = ["id", "created_at", "updated_at"]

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

        unique = UniqueValidator(
            queryset=Patient.objects.all(), message="Já existe um paciente com este CPF."
        )
        unique.instance = self.instance
        unique(cpf, self.fields["cpf"])
        return cpf

    def validate(self, attrs):
        if self.instance is None and "cpf" not in attrs:
            raise serializers.ValidationError({"cpf": ["Este campo é obrigatório."]})
        return attrs


class PatientListSerializer(serializers.ModelSerializer):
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

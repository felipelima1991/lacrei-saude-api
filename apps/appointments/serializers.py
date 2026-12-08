from decimal import Decimal

from django.utils import timezone
from rest_framework import serializers

from apps.appointments.models import Appointment
from apps.core.fields import SanitizedCharField
from apps.patients.models import Patient
from apps.patients.serializers import PatientSummarySerializer
from apps.professionals.models import Professional
from apps.professionals.serializers import ProfessionalSummarySerializer


class AppointmentSerializer(serializers.ModelSerializer):
    """Leitura detalhada e escrita (create/update)."""

    professional = serializers.PrimaryKeyRelatedField(queryset=Professional.objects.all())
    professional_detail = ProfessionalSummarySerializer(source="professional", read_only=True)
    patient = serializers.PrimaryKeyRelatedField(queryset=Patient.objects.all())
    patient_detail = PatientSummarySerializer(source="patient", read_only=True)
    price = serializers.DecimalField(
        max_digits=10, decimal_places=2, min_value=Decimal("0.00"), coerce_to_string=True
    )
    notes = SanitizedCharField(max_length=2000, required=False, allow_blank=True, multiline=True)

    class Meta:
        model = Appointment
        fields = [
            "id",
            "date",
            "status",
            "professional",
            "professional_detail",
            "patient",
            "patient_detail",
            "price",
            "notes",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]
        # Desliga o validador automático gerado a partir da UniqueConstraint (mensagem
        # genérica "devem criar um set único"). A regra é checada em _validate_slot_available
        # com mensagem clara; a constraint no banco segue cobrindo a corrida (-> 409).
        validators = []

    def validate_date(self, value):
        # Em updates, só valida se a data mudou: permite editar observações de uma
        # consulta já realizada sem "reagendá-la" para o futuro.
        date_changed = self.instance is None or self.instance.date != value
        if date_changed and value <= timezone.now():
            raise serializers.ValidationError("A consulta deve ser agendada para uma data futura.")
        return value

    def validate(self, attrs):
        attrs = super().validate(attrs)
        self._validate_slot_available(attrs)
        return attrs

    def _validate_slot_available(self, attrs) -> None:
        """Checagem amigável; a garantia real é a UniqueConstraint (corrida -> 409)."""
        instance = self.instance
        status = attrs.get("status", getattr(instance, "status", Appointment.Status.SCHEDULED))
        if status != Appointment.Status.SCHEDULED:
            return
        professional = attrs.get("professional", getattr(instance, "professional", None))
        date = attrs.get("date", getattr(instance, "date", None))
        clash = Appointment.objects.filter(
            professional=professional, date=date, status=Appointment.Status.SCHEDULED
        )
        if instance is not None:
            clash = clash.exclude(pk=instance.pk)
        if clash.exists():
            raise serializers.ValidationError(
                {"date": ["O profissional já possui consulta agendada neste horário."]}
            )


class AppointmentListSerializer(serializers.ModelSerializer):
    """Listagem: omite `notes` (dado sensível) — minimização de exposição."""

    professional = serializers.PrimaryKeyRelatedField(read_only=True)
    professional_detail = ProfessionalSummarySerializer(source="professional", read_only=True)
    patient = serializers.PrimaryKeyRelatedField(read_only=True)
    patient_detail = PatientSummarySerializer(source="patient", read_only=True)

    class Meta:
        model = Appointment
        fields = [
            "id",
            "date",
            "status",
            "professional",
            "professional_detail",
            "patient",
            "patient_detail",
            "price",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields

from decimal import Decimal

from django.utils import timezone
from rest_framework import exceptions, serializers

from apps.appointments.models import Appointment
from apps.core.fields import SanitizedCharField
from apps.core.permissions import (
    is_admin,
    patient_profile,
    professional_profile,
    request_user,
)
from apps.patients.models import Patient
from apps.patients.serializers import PatientSummarySerializer
from apps.professionals.models import Professional
from apps.professionals.serializers import ProfessionalSummarySerializer


class AppointmentSerializer(serializers.ModelSerializer):
    """Leitura detalhada e escrita (create/update)."""

    professional = serializers.PrimaryKeyRelatedField(queryset=Professional.objects.all())
    professional_detail = ProfessionalSummarySerializer(source="professional", read_only=True)
    # O queryset real é restrito ao escopo do usuário em __init__: um paciente fora do
    # escopo recebe o mesmo 400 "objeto não existe" de um ID inexistente (sem enumeração).
    patient = serializers.PrimaryKeyRelatedField(queryset=Patient.objects.all())
    patient_detail = PatientSummarySerializer(source="patient", read_only=True)
    price = serializers.DecimalField(
        max_digits=10,
        decimal_places=2,
        min_value=Decimal("0.00"),
        coerce_to_string=True,
        required=False,
        help_text="Definido pelo profissional ou pelo admin. Agendado pelo paciente: 0.00 "
        "até o profissional definir.",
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

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        user = request_user(self)
        if user is not None:
            self.fields["patient"].queryset = Patient.objects.visible_to(user)
        # Valor é obrigatório para quem o define (admin e profissional); o paciente agenda
        # sem valor e a consulta nasce com 0.00 até o profissional definir.
        self.fields["price"].required = (
            user is None or is_admin(user) or professional_profile(user) is not None
        )

    def validate_date(self, value):
        # Em updates, só valida se a data mudou: permite editar observações de uma
        # consulta já realizada sem "reagendá-la" para o futuro.
        date_changed = self.instance is None or self.instance.date != value
        if date_changed and value <= timezone.now():
            raise serializers.ValidationError("A consulta deve ser agendada para uma data futura.")
        return value

    def validate(self, attrs):
        attrs = super().validate(attrs)
        self._apply_role_rules(attrs)
        self._validate_slot_available(attrs)
        return attrs

    def _apply_role_rules(self, attrs) -> None:
        """Autorização por campo (403). O escopo (404) já foi aplicado pela view."""
        user = request_user(self)
        if user is None or is_admin(user):
            return

        my_professional = professional_profile(user)
        my_patient = patient_profile(user)
        if self.instance is None:
            as_professional = my_professional is not None and (
                attrs["professional"].pk == my_professional.pk
            )
            as_patient = my_patient is not None and attrs["patient"].pk == my_patient.pk
            if not (as_professional or as_patient):
                raise exceptions.PermissionDenied("Você só pode agendar consultas em que é parte.")
            if not as_professional:
                if attrs.get("price", Decimal("0.00")) != Decimal("0.00"):
                    raise exceptions.PermissionDenied(
                        "Só o profissional ou o admin define o valor."
                    )
                attrs["price"] = Decimal("0.00")
            return

        instance = self.instance
        is_the_professional = (
            my_professional is not None and instance.professional_id == my_professional.pk
        )
        changed = {field for field, value in attrs.items() if getattr(instance, field) != value}
        forbidden = changed & {"professional", "patient"}  # ninguém além do admin transfere
        if not is_the_professional:
            if "price" in changed:
                forbidden.add("price")
            if "status" in changed and attrs["status"] != Appointment.Status.CANCELLED:
                forbidden.add("status")
        if forbidden:
            raise exceptions.PermissionDenied(
                f"Seu perfil não pode alterar: {', '.join(sorted(forbidden))}."
            )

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

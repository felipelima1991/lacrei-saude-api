from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.payments.models import Payment
from apps.payments.services.payment_service import calculate_split


class ChargeRequestSerializer(serializers.Serializer):
    billing_type = serializers.ChoiceField(
        choices=Payment.BillingType.choices, default=Payment.BillingType.PIX
    )
    due_date = serializers.DateField(
        required=False, help_text="Vencimento (AAAA-MM-DD). Padrão: hoje."
    )


class SplitSerializer(serializers.Serializer):
    platform_fee_percent = serializers.DecimalField(max_digits=5, decimal_places=2)
    professional_percent = serializers.DecimalField(max_digits=5, decimal_places=2)
    professional_wallet_id = serializers.CharField()
    estimated_professional_amount = serializers.DecimalField(max_digits=10, decimal_places=2)
    estimated_platform_amount = serializers.DecimalField(max_digits=10, decimal_places=2)
    note = serializers.CharField()


class PaymentSerializer(serializers.ModelSerializer):
    split = serializers.SerializerMethodField()

    class Meta:
        model = Payment
        fields = [
            "id",
            "appointment",
            "gateway",
            "external_id",
            "status",
            "billing_type",
            "value",
            "due_date",
            "invoice_url",
            "last_error",
            "split",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields

    @extend_schema_field(SplitSerializer)
    def get_split(self, obj: Payment) -> dict:
        breakdown = calculate_split(obj.value, obj.platform_fee_percent)
        return SplitSerializer(
            {
                "platform_fee_percent": obj.platform_fee_percent,
                "professional_percent": obj.professional_split_percent,
                "professional_wallet_id": obj.professional_wallet_id,
                "estimated_professional_amount": breakdown.estimated_professional_amount,
                "estimated_platform_amount": breakdown.estimated_platform_amount,
                "note": "Valores estimados sobre o bruto; o Asaas aplica o split "
                "sobre o valor líquido (após a tarifa dele).",
            }
        ).data

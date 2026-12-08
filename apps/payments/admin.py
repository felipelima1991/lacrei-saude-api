from django.contrib import admin

from apps.payments.models import Payment, WebhookEvent


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ["external_id", "status", "value", "due_date", "gateway"]
    list_filter = ["status", "gateway", "billing_type"]
    search_fields = ["external_id"]
    readonly_fields = [f.name for f in Payment._meta.fields]

    def has_add_permission(self, request):
        return False  # cobranças nascem só pelo fluxo da API


@admin.register(WebhookEvent)
class WebhookEventAdmin(admin.ModelAdmin):
    list_display = ["event_type", "event_id", "external_payment_id", "created_at"]
    readonly_fields = [f.name for f in WebhookEvent._meta.fields]

from django.urls import path

from apps.payments.views import AsaasWebhookView, ChargeAppointmentView

urlpatterns = [
    path(
        "appointments/<uuid:pk>/charge/", ChargeAppointmentView.as_view(), name="appointment-charge"
    ),
    path("webhooks/asaas/", AsaasWebhookView.as_view(), name="asaas-webhook"),
]

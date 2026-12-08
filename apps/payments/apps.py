from django.apps import AppConfig


class PaymentsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.payments"
    label = "payments"

    def ready(self) -> None:
        from apps.payments import schema  # noqa: F401, PLC0415 — registra a extensão OpenAPI

from django.contrib import admin

from apps.patients.models import Patient


@admin.register(Patient)
class PatientAdmin(admin.ModelAdmin):
    # O admin também não exibe o CPF completo.
    list_display = ["social_name", "created_at"]
    search_fields = ["social_name"]
    fields = [
        "id",
        "social_name",
        "cpf_masked",
        "email",
        "user",
        "asaas_customer_id",
        "created_at",
    ]
    raw_id_fields = ["user"]
    readonly_fields = ["id", "cpf_masked", "asaas_customer_id", "created_at"]

    def has_add_permission(self, request):
        return False  # cadastro só pela API, que valida o CPF

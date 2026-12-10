from django.contrib import admin

from apps.professionals.models import Professional


@admin.register(Professional)
class ProfessionalAdmin(admin.ModelAdmin):
    list_display = ["social_name", "profession", "created_at"]
    search_fields = ["social_name", "profession"]
    readonly_fields = ["id", "created_at", "updated_at"]
    raw_id_fields = ["user"]

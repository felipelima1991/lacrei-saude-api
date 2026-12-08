from django.contrib import admin

from apps.appointments.models import Appointment


@admin.register(Appointment)
class AppointmentAdmin(admin.ModelAdmin):
    list_display = ["date", "professional", "status"]
    list_filter = ["status"]
    list_select_related = ["professional"]
    raw_id_fields = ["professional"]
    readonly_fields = ["id", "created_at", "updated_at"]

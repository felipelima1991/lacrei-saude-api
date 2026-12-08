import django_filters

from apps.appointments.models import Appointment


class AppointmentFilter(django_filters.FilterSet):
    professional_id = django_filters.UUIDFilter(field_name="professional_id")
    patient_id = django_filters.UUIDFilter(field_name="patient_id")
    date_after = django_filters.IsoDateTimeFilter(field_name="date", lookup_expr="gte")
    date_before = django_filters.IsoDateTimeFilter(field_name="date", lookup_expr="lte")
    status = django_filters.ChoiceFilter(choices=Appointment.Status.choices)

    class Meta:
        model = Appointment
        fields = ["professional_id", "patient_id", "status", "date_after", "date_before"]

import django_filters

from apps.professionals.models import Professional


class ProfessionalFilter(django_filters.FilterSet):
    social_name = django_filters.CharFilter(lookup_expr="icontains")
    profession = django_filters.CharFilter(lookup_expr="icontains")

    class Meta:
        model = Professional
        fields = ["social_name", "profession"]

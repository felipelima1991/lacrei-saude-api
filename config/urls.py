from django.conf import settings
from django.contrib import admin
from django.urls import include, path

api_v1 = [
    # Rotas de professionals/appointments/auth entram na Fase 2.
]

urlpatterns = [
    path(settings.ADMIN_URL, admin.site.urls),
    path("api/", include("apps.core.urls")),
    path("api/v1/", include(api_v1)),
]

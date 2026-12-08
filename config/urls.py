from django.conf import settings
from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularRedocView, SpectacularSwaggerView
from rest_framework.routers import DefaultRouter

from apps.appointments.views import AppointmentViewSet
from apps.core.auth_views import ThrottledTokenObtainPairView, ThrottledTokenRefreshView
from apps.patients.views import PatientViewSet
from apps.payments.views import PaymentViewSet
from apps.professionals.views import ProfessionalViewSet

router = DefaultRouter()
router.include_root_view = False
router.register("professionals", ProfessionalViewSet, basename="professional")
router.register("patients", PatientViewSet, basename="patient")
router.register("appointments", AppointmentViewSet, basename="appointment")
router.register("payments", PaymentViewSet, basename="payment")

api_v1 = [
    path("auth/token/", ThrottledTokenObtainPairView.as_view(), name="token_obtain_pair"),
    path("auth/token/refresh/", ThrottledTokenRefreshView.as_view(), name="token_refresh"),
    path("", include("apps.payments.urls")),
    *router.urls,
]

docs = [
    path("schema/", SpectacularAPIView.as_view(), name="schema"),
    path("docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="swagger-ui"),
    path("redoc/", SpectacularRedocView.as_view(url_name="schema"), name="redoc"),
]

urlpatterns = [
    path(settings.ADMIN_URL, admin.site.urls),
    path("api/", include("apps.core.urls")),
    path("api/", include(docs)),
    path("api/v1/", include(api_v1)),
]

# Respostas JSON também para erros fora do DRF (rotas inexistentes, 500 não tratado).
handler400 = "apps.core.handlers.bad_request"
handler403 = "apps.core.handlers.permission_denied"
handler404 = "apps.core.handlers.page_not_found"
handler500 = "apps.core.handlers.server_error"

"""Configurações comuns a todos os ambientes.

Toda configuração sensível ou dependente de ambiente vem de variáveis de ambiente
(12-factor). Os módulos dev/test/prod apenas sobrescrevem o necessário.
"""

import os
from datetime import timedelta
from pathlib import Path

import environ
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent.parent

env = environ.Env()
environ.Env.read_env(BASE_DIR / ".env", overwrite=False)

# --------------------------------------------------------------------------
# Núcleo
# --------------------------------------------------------------------------
SECRET_KEY = env("DJANGO_SECRET_KEY")
DEBUG = env.bool("DJANGO_DEBUG", default=False)
ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS", default=[])
ADMIN_URL = env("DJANGO_ADMIN_URL", default="admin/")

DJANGO_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
]
THIRD_PARTY_APPS = [
    "rest_framework",
    "rest_framework_simplejwt",
    "django_filters",
    "corsheaders",
    "drf_spectacular",
    "drf_spectacular_sidecar",  # Swagger/Redoc servidos localmente, sem CDN de terceiros
]
LOCAL_APPS = [
    "apps.core",
    "apps.professionals",
    "apps.patients",
    "apps.appointments",
    "apps.payments",
]
INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "apps.core.middleware.RequestLoggingMiddleware",  # cedo: mede e loga tudo abaixo dele
    # Serve /static/ (Swagger/Redoc via sidecar e admin) sem depender de nginx/S3.
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "corsheaders.middleware.CorsMiddleware",  # deve vir antes de CommonMiddleware
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# --------------------------------------------------------------------------
# Banco de dados
# --------------------------------------------------------------------------
DATABASES = {"default": env.db("DATABASE_URL")}
DATABASES["default"]["CONN_MAX_AGE"] = env.int("DB_CONN_MAX_AGE", default=60)
DATABASES["default"]["CONN_HEALTH_CHECKS"] = True
DATABASES["default"]["ATOMIC_REQUESTS"] = True  # consistência: cada request é uma transação
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --------------------------------------------------------------------------
# Senhas, i18n, estáticos
# --------------------------------------------------------------------------
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 12},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "pt-br"
TIME_ZONE = "America/Sao_Paulo"
USE_I18N = True
USE_TZ = True  # datas sempre armazenadas em UTC

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# --------------------------------------------------------------------------
# Django REST Framework
# --------------------------------------------------------------------------
REST_FRAMEWORK = {
    # Seguro por padrão: tudo exige autenticação, exceções são explícitas na view.
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_FILTER_BACKENDS": [
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.OrderingFilter",
    ],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 20,
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    # Rate limiting básico contra força bruta / abuso
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "anon": "30/minute",
        "user": "300/minute",
        "auth": "5/minute",
        # Busca exata por CPF (admin): baixa por desenho, dificulta varredura de CPFs.
        "cpf_search": "10/minute",
    },
    "EXCEPTION_HANDLER": "apps.core.exceptions.api_exception_handler",
    "NON_FIELD_ERRORS_KEY": "non_field_errors",
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=env.int("JWT_ACCESS_TOKEN_LIFETIME_MINUTES", 15)),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=env.int("JWT_REFRESH_TOKEN_LIFETIME_DAYS", 1)),
    "ROTATE_REFRESH_TOKENS": True,
    "UPDATE_LAST_LOGIN": True,
    "AUTH_HEADER_TYPES": ("Bearer",),
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Lacrei Saúde — API de Consultas",
    "DESCRIPTION": (
        "API de gerenciamento de profissionais de saúde, pacientes, consultas e cobranças "
        "com split de pagamento (Asaas).\n\n"
        "**Autenticação:** `POST /api/v1/auth/token/` com usuário e senha devolve um "
        "`access` (JWT, 15 min) e um `refresh`. Envie `Authorization: Bearer <access>`. "
        "Clique em *Authorize* para testar aqui.\n\n"
        "**Erros:** todas as falhas seguem o schema `Error` "
        '(`{"error": {status_code, code, message, details}}`).\n\n'
        "**Privacidade (LGPD):** `social_name` é o identificador das pessoas. O CPF do "
        "paciente é *write-only* (respostas trazem só `cpf_masked`) e observações clínicas "
        "(`notes`) aparecem apenas no detalhe da consulta."
    ),
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "SERVE_PERMISSIONS": ["rest_framework.permissions.AllowAny"],
    "SERVE_AUTHENTICATION": [],
    "COMPONENT_SPLIT_REQUEST": True,
    "ENUM_NAME_OVERRIDES": {
        "AppointmentStatusEnum": "apps.appointments.models.Appointment.Status",
        "PaymentStatusEnum": "apps.payments.models.Payment.Status",
        "BillingTypeEnum": "apps.payments.models.Payment.BillingType",
    },  # schemas distintos p/ request e response (read/write-only)
    "SWAGGER_UI_DIST": "SIDECAR",
    "SWAGGER_UI_FAVICON_HREF": "SIDECAR",
    "REDOC_DIST": "SIDECAR",
    "SWAGGER_UI_SETTINGS": {"persistAuthorization": True, "displayRequestDuration": True},
    "POSTPROCESSING_HOOKS": [
        "drf_spectacular.hooks.postprocess_schema_enums",
        "apps.core.openapi.add_standard_error_responses",
    ],
    "TAGS": [
        {"name": "auth", "description": "Obtenção e renovação de tokens JWT"},
        {"name": "professionals", "description": "Profissionais de saúde"},
        {"name": "patients", "description": "Pacientes (cadastro mínimo)"},
        {"name": "appointments", "description": "Consultas"},
        {"name": "payments", "description": "Cobrança com split via Asaas"},
        {"name": "health", "description": "Healthcheck"},
    ],
}

# --------------------------------------------------------------------------
# CORS / CSRF — restritivo, origens explícitas via env
# --------------------------------------------------------------------------
CORS_ALLOWED_ORIGINS = env.list("CORS_ALLOWED_ORIGINS", default=[])
CORS_ALLOW_CREDENTIALS = False  # API stateless via Bearer token; não precisa de cookies
CORS_URLS_REGEX = r"^/api/.*$"
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=[])

# --------------------------------------------------------------------------
# Headers de segurança comuns a todos os ambientes
# --------------------------------------------------------------------------
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"

# --------------------------------------------------------------------------
# Logging estruturado (JSON) — sem dados sensíveis (LGPD)
# --------------------------------------------------------------------------
LOG_LEVEL = env("LOG_LEVEL", default="INFO")
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "json": {
            "()": "pythonjsonlogger.json.JsonFormatter",
            "fmt": "%(asctime)s %(levelname)s %(name)s %(message)s",
            "rename_fields": {"asctime": "timestamp", "levelname": "level"},
        },
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "json"},
    },
    "root": {"handlers": ["console"], "level": LOG_LEVEL},
    "loggers": {
        "django": {"handlers": ["console"], "level": LOG_LEVEL, "propagate": False},
        # O access log estruturado (inclui 4xx e falhas de auth) é o RequestLoggingMiddleware.
        # django.request fica só para 5xx, que traz o stacktrace — evita log duplicado.
        "django.request": {"handlers": ["console"], "level": "ERROR", "propagate": False},
        "django.server": {"handlers": ["console"], "level": "ERROR", "propagate": False},
        # django.security loga DisallowedHost, SuspiciousOperation etc.
        "django.security": {"handlers": ["console"], "level": "WARNING", "propagate": False},
        "apps": {"handlers": ["console"], "level": LOG_LEVEL, "propagate": False},
        # httpx loga a URL completa em INFO: se um dia uma query string carregar dado
        # pessoal (ex.: ?cpfCnpj=), ele iria para o log. Só warnings/erros.
        "httpx": {"handlers": ["console"], "level": "WARNING", "propagate": False},
        "httpcore": {"handlers": ["console"], "level": "WARNING", "propagate": False},
    },
}

# --------------------------------------------------------------------------
# Integração Asaas (Fase 3)
# --------------------------------------------------------------------------
# mock (padrão: sem rede) | http (chamadas reais ao sandbox/produção)
ASAAS_GATEWAY = env("ASAAS_GATEWAY", default="mock")
if ASAAS_GATEWAY not in {"mock", "http"}:
    raise ImproperlyConfigured("ASAAS_GATEWAY deve ser 'mock' ou 'http'.")
ASAAS_API_URL = env("ASAAS_API_URL", default="https://api-sandbox.asaas.com/v3")
# Lidos direto do ambiente, sem o django-environ: ele trata todo valor que começa com "$"
# como referência a outra variável, e as chaves do Asaas começam com "$aact_" — a chave
# viraria silenciosamente uma string vazia.
ASAAS_API_KEY = os.environ.get("ASAAS_API_KEY", "")
# String -> Decimal no serviço: nunca float para dinheiro/percentual.
ASAAS_PLATFORM_FEE_PERCENT = env("ASAAS_PLATFORM_FEE_PERCENT", default="10.00")
ASAAS_WEBHOOK_TOKEN = os.environ.get("ASAAS_WEBHOOK_TOKEN", "")
ASAAS_TIMEOUT_SECONDS = env.float("ASAAS_TIMEOUT_SECONDS", default=10.0)
ASAAS_CONNECT_TIMEOUT_SECONDS = env.float("ASAAS_CONNECT_TIMEOUT_SECONDS", default=5.0)
# Repetições só onde é seguro (GETs, e POSTs que nem conectaram). Veja asaas_service.py.
ASAAS_MAX_RETRIES = env.int("ASAAS_MAX_RETRIES", default=2)
# Prazo em que uma tentativa de cobrança é "dona" da cobrança pendente. Precisa ser maior
# que a duração máxima das chamadas ao provedor (timeouts x tentativas), senão uma segunda
# requisição poderia iniciar uma tentativa paralela.
PAYMENT_GATEWAY_LEASE_SECONDS = env.int("PAYMENT_GATEWAY_LEASE_SECONDS", default=90)

# --------------------------------------------------------------------------
# Proteção de dados pessoais em repouso (CPF) — veja docs/data-protection.md
# --------------------------------------------------------------------------
# Chaves Fernet separadas por vírgula: a PRIMEIRA cifra, todas decifram (rotação).
FIELD_ENCRYPTION_KEYS = env.list("FIELD_ENCRYPTION_KEYS", default=[])
# Chave do HMAC do blind index (unicidade e busca exata sem guardar o CPF puro).
BLIND_INDEX_KEY = env("BLIND_INDEX_KEY", default="")
# Chaves que só existem para dev/teste: produção se recusa a subir com elas.
DEV_ONLY_ENCRYPTION_KEYS = {
    "ZGV2LW9ubHktZmVybmV0LWtleS1ub3Qtc2VjcmV0ISE=",
    "dGVzdC1vbmx5LWZlcm5ldC1rZXktbm90LXNlY3JldCE=",
    "dGVzdC1vbmx5LW9sZC1rZXktZm9yLXJvdGF0aW9uISE=",
}
DEV_ONLY_BLIND_INDEX_KEYS = {
    "dev-only-blind-index-key-not-secret-0123456789",
    "test-only-blind-index-key-not-secret-0123456789",
}

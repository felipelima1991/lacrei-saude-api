"""Produção (AWS). Valida `python manage.py check --deploy` sem warnings."""

from django.core.exceptions import ImproperlyConfigured

from .base import *

# Falha rápida: sem as chaves (ou com as chaves públicas de dev/teste), o CPF ficaria
# ilegível ou protegido por um segredo que está no repositório.
if not FIELD_ENCRYPTION_KEYS or set(FIELD_ENCRYPTION_KEYS) & DEV_ONLY_ENCRYPTION_KEYS:
    raise ImproperlyConfigured("FIELD_ENCRYPTION_KEYS ausente ou com chave de dev/teste.")
if len(BLIND_INDEX_KEY) < 32 or BLIND_INDEX_KEY in DEV_ONLY_BLIND_INDEX_KEYS:  # noqa: PLR2004
    raise ImproperlyConfigured("BLIND_INDEX_KEY ausente, curta ou de dev/teste.")

# Asaas real: chave do ambiente certo e webhook com token forte (a doc exige 32 a 255).
if ASAAS_GATEWAY == "http":
    _sandbox_url = "sandbox" in ASAAS_API_URL
    _sandbox_key = ASAAS_API_KEY.startswith("$aact_hmlg_")
    if not ASAAS_API_KEY or _sandbox_url != _sandbox_key:
        raise ImproperlyConfigured("ASAAS_API_KEY ausente ou de outro ambiente que ASAAS_API_URL.")
    if len(ASAAS_WEBHOOK_TOKEN) < 32:  # noqa: PLR2004
        raise ImproperlyConfigured("ASAAS_WEBHOOK_TOKEN deve ter ao menos 32 caracteres.")

DEBUG = False

# Atrás de ALB/CloudFront: confia no header de protocolo do proxy.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = env.bool("DJANGO_SECURE_SSL_REDIRECT", default=True)
# O healthcheck do ALB é HTTP interno; não pode ser redirecionado.
SECURE_REDIRECT_EXEMPT = [r"^api/health/$"]

SECURE_HSTS_SECONDS = env.int("DJANGO_SECURE_HSTS_SECONDS", default=31_536_000)
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True

SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SESSION_COOKIE_HTTPONLY = True

# Arquivos estáticos com hash no nome + gzip/brotli: cache "immutable" no navegador/CDN.
# (Requer collectstatic, executado no build da imagem.)
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

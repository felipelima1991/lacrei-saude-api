"""Produção (AWS). Valida `python manage.py check --deploy` sem warnings."""

from .base import *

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

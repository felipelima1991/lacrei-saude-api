"""Desenvolvimento local."""

from .base import *

DEBUG = env.bool("DJANGO_DEBUG", default=True)

# Browsable API ajuda no desenvolvimento; nunca habilitada em produção.
REST_FRAMEWORK["DEFAULT_RENDERER_CLASSES"] = [
    "rest_framework.renderers.JSONRenderer",
    "rest_framework.renderers.BrowsableAPIRenderer",
]
REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"] = {
    "anon": "1000/minute",
    "user": "5000/minute",
    "auth": "100/minute",
}

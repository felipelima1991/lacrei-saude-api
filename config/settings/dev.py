"""Desenvolvimento local."""

import copy
import warnings

from .base import *

# STATIC_ROOT só existe após collectstatic (feito no build da imagem de produção).
warnings.filterwarnings("ignore", message="No directory at", module="whitenoise.base")

DEBUG = env.bool("DJANGO_DEBUG", default=True)

REST_FRAMEWORK = copy.deepcopy(REST_FRAMEWORK)  # não mutar o dict do módulo base

# Browsable API ajuda no desenvolvimento; nunca habilitada em produção.
REST_FRAMEWORK["DEFAULT_RENDERER_CLASSES"] = [
    "rest_framework.renderers.JSONRenderer",
    "rest_framework.renderers.BrowsableAPIRenderer",
]
REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"] = {
    "anon": "1000/minute",
    "user": "5000/minute",
    "auth": "100/minute",
    "cpf_search": "100/minute",
}

# Chaves fixas só de desenvolvimento, para o `docker compose up` funcionar sem configurar
# nada. São públicas (estão no código) e produção recusa subir com elas.
FIELD_ENCRYPTION_KEYS = FIELD_ENCRYPTION_KEYS or ["ZGV2LW9ubHktZmVybmV0LWtleS1ub3Qtc2VjcmV0ISE="]
BLIND_INDEX_KEY = BLIND_INDEX_KEY or "dev-only-blind-index-key-not-secret-0123456789"

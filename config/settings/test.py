"""Execução de testes (local e CI)."""

import copy
import warnings

from .base import *

# STATIC_ROOT só existe após collectstatic (feito no build da imagem de produção).
warnings.filterwarnings("ignore", message="No directory at", module="whitenoise.base")

DEBUG = False
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]  # testes mais rápidos

# Cópias: alterar os dicts importados do base mutaria o próprio módulo base.
REST_FRAMEWORK = copy.deepcopy(REST_FRAMEWORK)
LOGGING = copy.deepcopy(LOGGING)

# Throttling desligado para não gerar flakiness nos testes.
REST_FRAMEWORK["DEFAULT_THROTTLE_CLASSES"] = []
REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"] = {"anon": None, "user": None, "auth": None}

LOGGING["root"]["level"] = "CRITICAL"
for _logger in LOGGING["loggers"].values():
    _logger["level"] = "CRITICAL"

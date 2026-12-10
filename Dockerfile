# syntax=docker/dockerfile:1.7
# ============================================================================
# Stage 1 — base: Python + variáveis comuns
# ============================================================================
FROM python:3.13-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    VIRTUAL_ENV=/opt/venv \
    PATH="/opt/venv/bin:$PATH"

WORKDIR /app

# ============================================================================
# Stage 2 — builder: resolve dependências de produção com Poetry
# Poetry fica APENAS aqui; a imagem final não o carrega.
# ============================================================================
FROM base AS builder

ENV POETRY_VERSION=2.4.3 \
    POETRY_NO_INTERACTION=1 \
    POETRY_VIRTUALENVS_CREATE=false

# Poetry isolado em /opt/poetry para não poluir o venv da aplicação.
RUN python -m venv /opt/poetry \
 && /opt/poetry/bin/pip install "poetry==${POETRY_VERSION}" \
 && python -m venv "$VIRTUAL_ENV"

COPY pyproject.toml poetry.lock ./
# Com VIRTUALENVS_CREATE=false e VIRTUAL_ENV ativo, o Poetry instala no /opt/venv.
RUN /opt/poetry/bin/poetry install --only main --no-root

# ============================================================================
# Stage 3 — dev: adiciona ferramentas de desenvolvimento (ruff, coverage)
# Usado pelo docker-compose local e para rodar testes em container.
# ============================================================================
FROM builder AS dev
RUN /opt/poetry/bin/poetry install --no-root
COPY . .
EXPOSE 8000
CMD ["python", "manage.py", "runserver", "0.0.0.0:8000"]

# ============================================================================
# Stage 4 — runtime: imagem final enxuta, sem Poetry, rodando como não-root
# ============================================================================
FROM base AS runtime

ARG GIT_SHA=unknown
LABEL org.opencontainers.image.title="lacrei-saude-api" \
      org.opencontainers.image.revision="${GIT_SHA}"

RUN groupadd --system app && useradd --system --gid app --no-create-home app

COPY --from=builder /opt/venv /opt/venv
COPY --chown=app:app . .

# collectstatic em build time: valores dummy apenas para o Django inicializar. As chaves de
# criptografia são geradas na hora e descartadas: nenhuma fica na imagem.
RUN chmod +x docker/entrypoint.sh \
 && DJANGO_SETTINGS_MODULE=config.settings.prod \
    DJANGO_SECRET_KEY=build-only-not-a-secret \
    DATABASE_URL=sqlite:////tmp/build.db \
    FIELD_ENCRYPTION_KEYS="$(python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')" \
    BLIND_INDEX_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')" \
    python manage.py collectstatic --noinput \
 && chown -R app:app /app/staticfiles

USER app
ENV DJANGO_SETTINGS_MODULE=config.settings.prod \
    APP_VERSION=${GIT_SHA}
EXPOSE 8000

# Healthcheck sem curl (não existe na imagem slim): usa o próprio Python.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health/', timeout=4).status == 200 else 1)"

ENTRYPOINT ["docker/entrypoint.sh"]
# Sem --access-logfile: o access log estruturado vem do RequestLoggingMiddleware.
# --timeout 60: acima do pior caso de uma cobrança (chamadas ao Asaas com timeouts e
# repetições) e igual ao idle timeout padrão do ALB. Abaixo do lease de 90 s: se um worker
# morrer no meio, o lease expira e a cobrança é retomada (docs/asaas-split.md).
CMD ["gunicorn", "config.wsgi:application", \
     "--bind", "0.0.0.0:8000", \
     "--workers", "3", \
     "--timeout", "60", \
     "--graceful-timeout", "30", \
     "--error-logfile", "-"]

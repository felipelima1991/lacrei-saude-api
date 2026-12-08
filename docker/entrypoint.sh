#!/bin/sh
# Entrypoint da imagem de runtime.
# Em produção (ECS), migrations rodam numa task one-off ANTES do deploy
# (RUN_MIGRATIONS=False nos serviços) para evitar corrida entre réplicas.
set -eu

if [ "${RUN_MIGRATIONS:-False}" = "True" ]; then
  echo '{"level":"INFO","message":"running_migrations"}'
  python manage.py migrate --noinput
fi

exec "$@"

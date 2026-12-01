#!/usr/bin/env bash
# Producción Linux. Ejecutar como el usuario propietario del repositorio.
# Lee .env; no lo modifica ni realiza pruebas reales de OpenAI.
set -Eeuo pipefail
umask 077

DEPLOY_ROOT="${TRUECA_DEPLOY_ROOT:-/srv/docker/tenetrueca}"
DEPLOY_BACKUP=""
DEPLOY_STEP="comprobaciones iniciales"

fail() { printf 'ERROR: %s\n' "$*" >&2; return 1; }
on_error() {
  local status=$?
  printf '\nDespliegue detenido durante: %s (código %s).\n' "$DEPLOY_STEP" "$status" >&2
  if [[ -n "$DEPLOY_BACKUP" ]]; then
    printf 'Copia de seguridad: %s\n' "$DEPLOY_BACKUP" >&2
  fi
  printf 'Revisa el fallo antes de arrancar servicios. No se hace rollback automático.\n' >&2
  exit "$status"
}
trap on_error ERR

cd "$DEPLOY_ROOT"
for executable in docker git flock tar cmp find id; do
  command -v "$executable" >/dev/null || fail "Falta el comando $executable."
done
# El volumen /app conserva los identificadores numéricos del servidor.
static_uid=$(id -u danidiaz)
static_gid=$(id -g danidiaz)
[[ -r .env && -r docker-compose.yml ]] || fail 'Faltan .env o docker-compose.yml.'
[[ -d app/.git || -f app/.git ]] || fail 'app/ no es el checkout esperado.'
docker compose version >/dev/null
docker info >/dev/null
exec 9> .update.lock
flock -n 9 || fail 'Ya hay otro despliegue en ejecución.'

dc() {
  # No incluir compose.mock.yml. Se conservan puertos, volúmenes y proxy del Compose base.
  docker compose -f docker-compose.yml -f app/compose.openai.yml "$@"
}
manage() {
  # Estas variables solo afectan al contenedor efímero, nunca a app/worker finales.
  local -a run_args=(run --rm -T --no-deps)
  if [[ "$1" == collectstatic ]]; then
    run_args+=(--user "$static_uid:$static_gid")
  fi
  dc "${run_args[@]}" \
    -e CI=true -e OPENAI_EVALUATION_BACKEND=disabled \
    -e OPENAI_LIVE_ENABLED=False -e OPENAI_API_KEY= \
    app python manage.py "$@"
}

[[ -z "$(git -C app status --porcelain)" ]] || fail 'Hay cambios locales en app/. Consérvalos antes de desplegar.'
DEPLOY_STEP="descargar la rama openai"
git -C app fetch origin refs/heads/openai:refs/remotes/origin/openai
if git -C app show-ref --verify --quiet refs/heads/openai; then
  git -C app merge-base --is-ancestor openai origin/openai || \
    fail 'La rama openai local no admite avance directo. No se descartan commits.'
fi
# Git puede sobrescribir archivos ignorados al incorporar una migración versionada.
# Si producción generó otra migración con ese nombre, detenerse antes de sustituirla.
while IFS= read -r migration; do
  if [[ -f "app/$migration" ]] && git -C app check-ignore -q -- "$migration"; then
    if ! git -C app show "origin/openai:$migration" | cmp -s - "app/$migration"; then
      fail "La migración ignorada app/$migration difiere de origin/openai. Revisa su historial antes de desplegar."
    fi
  fi
done < <(git -C app ls-tree -r --name-only origin/openai -- '*/migrations/*.py')

DEPLOY_STEP="detener aplicación y worker"
# También funciona en el primer despliegue, cuando aún no existe el override del worker.
if docker container inspect tenetrueca_evaluation_worker >/dev/null 2>&1; then
  docker stop --timeout 150 tenetrueca_evaluation_worker
fi
docker compose -f docker-compose.yml stop --timeout 150 app
[[ "$(docker inspect -f '{{.State.Running}}' tenetrueca_db)" == true ]] || \
  fail 'PostgreSQL debe estar arrancado para hacer la copia de seguridad.'

DEPLOY_STEP="copia de seguridad"
DEPLOY_BACKUP="$DEPLOY_ROOT/backups/$(date -u +%Y%m%dT%H%M%SZ)-$$"
mkdir -p "$DEPLOY_BACKUP"
git -C app rev-parse HEAD > "$DEPLOY_BACKUP/revision.txt"
cp -- .env docker-compose.yml "$DEPLOY_BACKUP/"
docker exec tenetrueca_db sh -c \
  'exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom' \
  > "$DEPLOY_BACKUP/database.dump"
[[ -s "$DEPLOY_BACKUP/database.dump" ]] || fail 'El dump de PostgreSQL está vacío.'
# Incluye fotos, local_settings.py, estáticos y todas las migraciones ignoradas por Git.
tar --exclude='app/.git' --exclude='app/.venv' --exclude='app/venv' \
  --exclude='__pycache__' -czf "$DEPLOY_BACKUP/app.tar.gz" app

DEPLOY_STEP="actualizar código"
# La máscara privada protege exclusivamente lock/backups; Git debe crear archivos
# normales legibles. Dejar 077 aquí produciría CSS/JS 0600 y carpetas 0700.
umask 022
if git -C app show-ref --verify --quiet refs/heads/openai; then
  git -C app switch openai
else
  git -C app switch --create openai --track origin/openai
fi
git -C app merge --ff-only origin/openai

DEPLOY_STEP="comprobar los archivos de migraciones"
for migration in \
  publications/migrations/0002_publicationphoto_file_size_publicationphoto_height_and_more.py \
  moderation/migrations/0001_initial.py; do
  [[ -f "app/$migration" ]] || fail "Falta app/$migration. Recupera las migraciones originales del entorno; no uses --fake."
done
dc config --quiet

DEPLOY_STEP="reconstruir dependencias"
dc build app evaluation_worker

DEPLOY_STEP="validar configuración real sin llamadas a OpenAI"
# CI=true activa el bloqueo del SDK en este proceso; no se instancia ni llama al cliente.
dc run --rm -T --no-deps -e CI=true app python - <<'PY'
import os
from decimal import Decimal

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'tenetrueca.settings')
import django
django.setup()
from django.conf import settings as s
from assistant.images import image_options

checks = {
    'OPENAI_EVALUATION_BACKEND=live': s.OPENAI_EVALUATION_BACKEND == 'live',
    'OPENAI_LIVE_ENABLED=True': s.OPENAI_LIVE_ENABLED is True,
    'OPENAI_MODEL=gpt-6-luna': s.OPENAI_MODEL == 'gpt-6-luna',
    'OPENAI_API_KEY configurada': bool(s.OPENAI_API_KEY) and s.OPENAI_API_KEY not in (
        'TU_CLAVE_DE_PRODUCCION', 'TU_CLAVE', 'fake-key'),
    'OPENAI_MAX_ATTEMPTS=1': s.OPENAI_MAX_ATTEMPTS == 1,
    'límite de solicitudes positivo': s.OPENAI_DAILY_REQUEST_LIMIT > 0,
    'salida entre 256 y 4096 tokens': 256 <= s.OPENAI_MAX_OUTPUT_TOKENS <= 4096,
    'timeout entre 5 y 120 segundos': 5 <= s.OPENAI_TIMEOUT_SECONDS <= 120,
    'límite de texto positivo': s.OPENAI_MAX_INPUT_BYTES > 0,
}
for name in ('OPENAI_DAILY_BUDGET_USD', 'OPENAI_REQUEST_RESERVE_USD',
             'OPENAI_INPUT_USD_PER_MILLION', 'OPENAI_OUTPUT_USD_PER_MILLION'):
    value = Decimal(getattr(s, name))
    checks[name + ' positivo y finito'] = value.is_finite() and value > 0
if all(checks.values()):
    checks['reserva no superior al presupuesto diario'] = (
        s.OPENAI_REQUEST_RESERVE_USD <= s.OPENAI_DAILY_BUDGET_USD)
invalid = [label for label, valid in checks.items() if not valid]
if invalid:
    raise SystemExit('Configuración inválida: ' + '; '.join(invalid))
options = image_options()
print('Configuración válida: modelo=gpt-6-luna; clave presente (oculta).')
print(f'Límites por día UTC: {s.OPENAI_DAILY_REQUEST_LIMIT} intentos, '
      f'{s.OPENAI_DAILY_BUDGET_USD} USD; reserva: {s.OPENAI_REQUEST_RESERVE_USD} USD.')
print(f'Tarifas configuradas USD/MTok: entrada={s.OPENAI_INPUT_USD_PER_MILLION}, '
      f'salida={s.OPENAI_OUTPUT_USD_PER_MILLION}.')
print(f'Imágenes: máximo {options.max_count}, {options.max_dimension} px, '
      f'JPEG calidad {options.quality}, detalle {options.detail}.')
PY

DEPLOY_STEP="comprobar y aplicar migraciones"
manage check
manage makemigrations --check --dry-run
manage migrate --plan
manage migrate --noinput
manage migrate --check

DEPLOY_STEP="recoger estáticos"
manage collectstatic --noinput

DEPLOY_STEP="comprobar permisos de estáticos públicos"
# También repara archivos creados por despliegues anteriores con umask 077.
for public_tree in app/static app/staticfiles; do
  if [[ -d "$public_tree" && ! -L "$public_tree" ]]; then
    # Un enlace dentro de los estáticos puede apuntar a medios privados.
    find -P "$public_tree" -type d -exec chmod 0755 {} +
    find -P "$public_tree" -type f -exec chmod 0644 {} +
  fi
done

DEPLOY_STEP="arrancar la aplicación"
dc up -d --no-deps --force-recreate app
# El comando solo comprueba Django/BD; no programa ni procesa evaluaciones.
dc exec -T -e CI=true -e OPENAI_LIVE_ENABLED=False -e OPENAI_API_KEY= \
  app python manage.py migrate --check

DEPLOY_STEP="arrancar el worker de producción"
printf '\nSe inicia el worker real: procesará la cola con los límites del .env.\n'
dc up -d --no-deps --force-recreate evaluation_worker
dc ps
printf '\nDespliegue completado. Copia de seguridad: %s\n' "$DEPLOY_BACKUP"
printf 'No se han ejecutado pruebas ni solicitudes de prueba a OpenAI.\n'
printf 'Comprueba los logs de app y evaluation_worker; el procesamiento normal puede generar consumo.\n'

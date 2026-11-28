#!/usr/bin/env bash
# Linux, checkout openai montado en /app. Usar en lugar de hacer git pull a mano.
set -euo pipefail
umask 022

usage() { echo "Uso: bash update-app.sh [--check]"; }
fail() { echo "ERROR: $*" >&2; exit 1; }
repo() { git -C app "$@"; }
web() { docker exec tenetrueca_app "$@"; }

case "${1:-}" in
  --help|-h) usage; exit 0 ;;
  --check|'') ;;
  *) usage >&2; exit 2 ;;
esac
[[ $# -le 1 ]] || { usage >&2; exit 2; }
cd "${TRUECA_DEPLOY_ROOT:-/srv/docker/tenetrueca}"
exec 9>>.update.lock
flock -n 9 || fail "Ya hay otro despliegue en curso."
[[ "$(repo symbolic-ref --short HEAD)" == openai ]] || fail "La rama activa debe ser openai."
status=$(repo status --porcelain)
[[ -z "$status" ]] || fail "Hay cambios locales en app/. Revisa git status antes de continuar."

head=$(repo rev-parse HEAD)
repo fetch origin refs/heads/openai:refs/remotes/origin/openai
target=$(repo rev-parse refs/remotes/origin/openai)
base=$head
assets=false
pending=.update-app.pending
if [[ -f "$pending" ]]; then
  read -r base assets < "$pending"
  repo merge-base --is-ancestor "$base" "$head" || fail "La rama divergió del despliegue pendiente. Revisa $pending."
  echo "Se retomará la actualización pendiente."
fi
repo merge-base --is-ancestor "$head" "$target" || fail "La rama no admite un avance directo."
if [[ "$head" == "$target" && ! -f "$pending" ]]; then
  echo "La rama openai ya está al día."
  exit 0
fi

# Ambos servicios montan el mismo checkout. Solo se admiten rutas de la web o de apoyo.
repo diff --stat "$base" "$target"
paths=$(repo -c core.quotepath=false diff --name-only --no-renames "$base" "$target")
while IFS= read -r path; do
  case "$path" in
    static/*|*/static/*) assets=true ;;
    templates/*|*/templates/*|*/templatetags/*|*/views.py|*/views/*.py|*/urls.py|*/forms.py|*/forms/*.py|*/admin.py) ;;
    chatbot/knowledge/*|chatbot/full_faq_*.py|*/locale/*/LC_MESSAGES/django.mo|*/locale/*/LC_MESSAGES/django.po) ;;
    */tests/*|*/tests.py|docs/*|*.md|.gitignore|deploy/update-app.sh|deploy/tests/*) ;;
    *) fail "El cambio en $path queda fuera del despliegue ligero. Usa el procedimiento completo." ;;
  esac
done <<< "$paths"

mount=$(docker inspect -f '{{.State.Running}} {{range .Mounts}}{{if eq .Destination "/app"}}{{.Type}} {{.Source}}{{end}}{{end}}' tenetrueca_app)
[[ "$mount" == "true bind $(cd app && pwd -P)" ]] || fail "tenetrueca_app debe estar en ejecución y montar este checkout en /app."
if [[ "$assets" == true ]]; then
  command -v rsync >/dev/null || fail "Se necesita rsync en el servidor para publicar los estáticos."
  [[ ! -L app/staticfiles ]] || fail "Revisa el destino de app/staticfiles antes de sincronizar."
fi
web python manage.py migrate --check || fail "Comprueba la conexión y las migraciones pendientes con el procedimiento completo."
if [[ "${1:-}" == --check ]]; then
  echo "Revisión completada para ${target:0:12}. Ejecuta el script sin --check para desplegar."
  exit 0
fi

# Conservar el intervalo incluso si HEAD ya avanzó y falló un paso posterior.
printf '%s %s\n' "$base" "$assets" > "$pending.tmp"
mv "$pending.tmp" "$pending"
trap 'echo "Actualización pendiente. Corrige el fallo y vuelve a ejecutar el script." >&2' ERR
repo merge --no-overwrite-ignore --ff-only "$target"
web python manage.py check
if [[ "$assets" == true ]]; then
  # Recoger primero en un directorio privado. También se propagan bajas y renombrados.
  stage=$(mktemp -d app/.update-static.XXXXXXXX)
  trap 'rm -rf -- "$stage"' EXIT
  docker exec --user "$(id -u):$(id -g)" -e "TRUECA_STATIC_STAGE=/app/${stage##*/}" tenetrueca_app \
    python manage.py shell -c '
import os
from django.core.management import call_command
from django.test import override_settings
with override_settings(STATIC_ROOT=os.environ["TRUECA_STATIC_STAGE"]):
    call_command("collectstatic", interactive=False, verbosity=0)
'
  [[ -n "$(ls -A "$stage")" ]] || fail "La recogida de estáticos produjo un directorio vacío."
  mkdir -p app/staticfiles
  rsync -rcp --chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r --delay-updates --delete-after "$stage/" app/staticfiles/
fi

# PID 1 puede ser Gunicorn o el shell que ejecutó migrate al arrancar el contenedor.
docker exec -i tenetrueca_app python - "${TRUECA_HEALTH_HOST:-tenetrueca.shidix.es}" <<'PY'
import http.client
import json
import os
from pathlib import Path
import signal
import sys
import time

def children(pid):
    return set(Path(f"/proc/{pid}/task/{pid}/children").read_text().split())

def is_gunicorn(pid):
    try:
        return Path(f"/proc/{pid}/comm").read_text().strip() == "gunicorn"
    except FileNotFoundError:
        return False

def worker_pids(master):
    return {pid for pid in children(master) if is_gunicorn(pid)}

masters = ["1"] if is_gunicorn("1") else [p for p in children("1") if is_gunicorn(p)]
if len(masters) != 1:
    sys.exit("No se pudo identificar el proceso principal de Gunicorn.")
master = masters[0]
old = worker_pids(master)
os.kill(int(master), signal.SIGHUP)
deadline = time.monotonic() + 60
while time.monotonic() < deadline:
    workers = worker_pids(master)
    if workers and old.isdisjoint(workers):
        conn = http.client.HTTPConnection("127.0.0.1", 8000, timeout=3)
        try:
            conn.request("GET", "/health/", headers={"Host": sys.argv[1], "X-Forwarded-Proto": "https"})
            response = conn.getresponse()
            if response.status == 200 and json.load(response).get("status") == "ok":
                break
        except (OSError, http.client.HTTPException, ValueError):
            pass
        finally:
            conn.close()
    time.sleep(0.5)
else:
    sys.exit("No se pudo verificar la recarga de Gunicorn y /health/. Revisa docker logs tenetrueca_app.")
PY
rm -- "$pending"
echo "Web actualizada a ${target:0:12}. Gunicorn recargado y /health/ correcto."

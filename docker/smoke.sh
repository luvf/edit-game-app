#!/bin/sh
# Run every kind of job once in the real images, and tell what failed.
#
# The stack is the deployment of docker-compose.yml: one container with the
# backend and Caddy, and a database next to it.
#
#   docker/smoke.sh                # with the graphics card: NVENC, CUDA, the model
#   docker/smoke.sh cpu            # without (the CI): no model, CPU encoders
#   docker/smoke.sh --keep         # leave the stack up afterwards, to look at it
#   IMAGE=<image> docker/smoke.sh  # that image, already built or pulled, as it is
#
# The stack is a throwaway one (project `editgame-smoke`): its own database
# and storage, removed at the end. The weights of the encoders are in the image;
# the auto-edit run is in the clients' one, which the GPU mode needs.
set -eu

mode=gpu
keep=0
for arg in "$@"; do
    case "$arg" in
        cpu) mode=cpu ;;
        --keep) keep=1 ;;
        *) echo "Unknown argument: $arg" >&2; exit 2 ;;
    esac
done

cd "$(dirname "$0")/.."
dir="$(mktemp -d)"
run="${AUTOEDIT_RUN:-}"

cat > "$dir/smoke.env" <<EOF
DJANGO_SECRET_KEY=smoke-test-only
DJANGO_ALLOWED_HOSTS=*
TOURNAMENTS_MEDIA_URL=http://localhost/tournois
POSTGRES_PASSWORD=smoke
STORAGE_DIR=$dir/unused
EOF
# Unless told otherwise, the run the image names.
if [ -n "$run" ]; then echo "AUTOEDIT_RUN=$run" >> "$dir/smoke.env"; fi
export SMOKE_ENV="$dir/smoke.env"

echo "DATABASE_URL=postgres://editgame:smoke@db:5432/editgame" >> "$dir/smoke.env"
# Without a card, the one container runs the lanes that need none.
[ "$mode" = cpu ] && echo "WORKERS=encode:1,upload:1" >> "$dir/smoke.env"
files="-f docker-compose.yml -f docker-compose.smoke.yml --profile with-db"
[ "$mode" = cpu ] && files="$files -f docker-compose.smoke-cpu.yml"
backend=app          # the service running the API and the workers
services="app db"
to_build="app"
compose() {
    # shellcheck disable=SC2086
    docker compose --env-file "$SMOKE_ENV" -p editgame-smoke $files "$@"
}

cleanup() {
    if [ "$keep" = 0 ]; then
        compose down -v --remove-orphans >/dev/null 2>&1 || true
        rm -rf "$dir"
    else
        echo "Stack left up: docker compose -p editgame-smoke ... (files in $dir)"
    fi
}
trap cleanup EXIT

# The front must answer on the port of the web server (80), not on the one of
# `ng serve` (4200): a machine where that port is taken cannot run the test.
if curl -s -o /dev/null --max-time 2 http://127.0.0.1:80/; then
    echo "Port 80 is already in use on this machine: stop what listens on it." >&2
    exit 1
fi

if [ -n "${IMAGE:-}" ]; then
    echo "== testing $IMAGE"
else
    echo "== building the images"
    # shellcheck disable=SC2086
    compose build $to_build
fi
echo "== starting: $services"
# shellcheck disable=SC2086
compose up -d $services

echo "== waiting for the backend"
tries=0
until compose exec -T "$backend" python manage.py migrate --check >/dev/null 2>&1; do
    tries=$((tries + 1))
    [ "$tries" -gt 60 ] && { compose logs --tail 40 "$backend"; echo "the backend never came up"; exit 1; }
    sleep 3
done

echo "== the jobs"
options="--front-url http://localhost --require-gpu"
[ "$mode" = cpu ] && options="--front-url http://localhost --skip-ml"
# shellcheck disable=SC2086
if compose exec -T "$backend" python manage.py smoke $options; then
    echo "== the front, from this machine, on the port of the web server"
    page="$(curl -fsS --max-time 10 http://localhost/ || true)"
    case "$page" in
        *"<app-root"*) echo "ok   http://localhost/ answers with the Angular page" ;;
        *) echo "FAIL http://localhost/ does not give the front"; exit 1 ;;
    esac
    echo "== SMOKE TEST PASSED"
else
    echo "== SMOKE TEST FAILED; the logs:"
    # shellcheck disable=SC2086
    compose logs --tail 60 $services
    exit 1
fi

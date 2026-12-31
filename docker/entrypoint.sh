#!/bin/sh
# The services of the backend image, one command each:
#   web        apply the migrations, then serve the API (gunicorn)
#   worker     run queued jobs (arguments go to `manage.py worker`)
#   scheduler  the periodic upkeep (disk check, interrupted uploads)
#   manage     any other `manage.py` command
#   all        the API, the workers, the scheduler and Caddy together (docker/all.sh)
set -e

wait_for_migrations() {
    # The workers start on a database the web service has migrated.
    until python manage.py migrate --check >/dev/null 2>&1; do
        echo "Waiting for the database and its migrations..."
        sleep 5
    done
}

command="${1:-web}"
[ $# -gt 0 ] && shift

case "$command" in
    web)
        python manage.py migrate --noinput
        exec gunicorn edit_game.wsgi:application \
            --bind 0.0.0.0:8000 \
            --workers "${GUNICORN_WORKERS:-3}" \
            --worker-class gthread \
            --threads "${GUNICORN_THREADS:-4}" \
            --timeout "${GUNICORN_TIMEOUT:-300}" \
            --access-logfile - \
            "$@"
        ;;
    worker)
        wait_for_migrations
        exec python manage.py worker "$@"
        ;;
    scheduler)
        wait_for_migrations
        exec python manage.py scheduler "$@"
        ;;
    all)
        exec /app/docker/all.sh
        ;;
    manage)
        exec python manage.py "$@"
        ;;
    *)
        exec "$command" "$@"
        ;;
esac

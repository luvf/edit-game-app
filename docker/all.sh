#!/bin/bash
# The whole backend in one container: the API, the workers and the scheduler.
#
# The workers it starts are named by WORKERS, "lane:slots" separated by commas
# (default "gpu:1,encode:1,upload:1"). A lane
# is a kind of job or a group of them (see core/utils/workers.py): "all:1"
# alone makes one worker that takes every job, one at a time.
#
# Caddy (HTTPS, the front, the static files, the videos: docker/Caddyfile) runs
# beside them, unless PROXY=0: for a deployment with a web server of its own,
# which then reaches the API on port 8000.
#
# The container lives as long as all of them do: when one stops, the others
# are stopped and the container exits, for the restart policy to start it
# again. A SIGTERM goes to all of them, the workers put their jobs back in the
# queue.
set -eu

# The run and the splitter of the image, in the cache volume when it lacks them.
/app/docker/seed.sh

# The database may come up after this container (or be briefly out of reach).
tries=0
until python manage.py migrate --noinput; do
    tries=$((tries + 1))
    [ "$tries" -ge 40 ] && { echo "The database stays out of reach."; exit 1; }
    echo "Waiting for the database..."
    sleep 3
done

pids=()
start() {
    "$@" &
    pids+=("$!")
}

IFS=',' read -r -a specs <<< "${WORKERS:-gpu:1,encode:1,upload:1}"
for spec in "${specs[@]}"; do
    lane="${spec%%:*}"
    slots="${spec#*:}"
    [ "$slots" = "$spec" ] && slots=1
    start python manage.py worker --kinds "$lane" --slots "$slots" --name "$lane"
done
start python manage.py scheduler
if [ "${PROXY:-1}" != 0 ]; then
    start caddy run --config /etc/caddy/Caddyfile --adapter caddyfile
fi
start gunicorn edit_game.wsgi:application \
    --bind 0.0.0.0:8000 \
    --workers "${GUNICORN_WORKERS:-3}" \
    --worker-class gthread \
    --threads "${GUNICORN_THREADS:-4}" \
    --timeout "${GUNICORN_TIMEOUT:-300}" \
    --access-logfile -

stop() {
    trap '' TERM INT
    kill "${pids[@]}" 2>/dev/null || true
    wait || true
}
trap 'stop; exit 143' TERM INT

# The first to end ends the container, with its status.
status=0
wait -n || status=$?
stop
exit "$status"

#!/bin/sh
# Copy the auto-edit run and the splitter of the image into the cache volume,
# what it does not have yet: a run trained since, or put there by hand, is
# never overwritten. Reads SEED (default /opt/autoedit-seed) and
# GAME_AUTOEDIT_CACHE (default /data/autoedit-cache).
set -eu

seed="${SEED:-/opt/autoedit-seed}"
cache="${GAME_AUTOEDIT_CACHE:-/data/autoedit-cache}"
[ -d "$seed" ] || exit 0

for kind in runs splitter; do
    [ -d "$seed/$kind" ] || continue
    mkdir -p "$cache/$kind"
    if [ "$kind" = runs ]; then
        for run in "$seed/runs"/*/; do
            name="$(basename "$run")"
            if [ ! -e "$cache/runs/$name" ]; then
                cp -r "$run" "$cache/runs/$name"
                echo "Seeded the run $name."
            fi
        done
    else
        for file in "$seed/$kind"/*; do
            name="$(basename "$file")"
            if [ ! -e "$cache/$kind/$name" ]; then
                cp -r "$file" "$cache/$kind/$name"
                echo "Seeded $kind/$name."
            fi
        done
    fi
done

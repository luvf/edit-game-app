# The models shipped in the image

`runs/<name>/` is a run of the auto-edit (`AUTOEDIT_RUN` names the one in use), and `splitter/` the game splitter. An image without
them has this notice only, and proposes no cut. The image carries the folder
under `/opt/autoedit-seed`;
`docker/seed.sh` copies what the `autoedit-cache` volume does not have yet
when the container starts. Runs trained afterwards live in the volume only,
and an update of the image never overwrites them.

Not here on purpose: how the models were trained, and on which games. Nothing
reads it to predict.

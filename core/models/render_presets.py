"""The render presets a person may ask for.

`PRESET_ARGS` of the render jobs knows every preset ever used, so the files
already rendered with an older one stay readable and a preset can come back by
being added here. Only what is listed here may be queued.
"""

# `low` and `medium` are quick; `high` is the one made for quality (AV1, slow),
# stored as `high_av1`. `youtube` is a 4K master: overkill, for the upload.
CUT_PRESETS = ("low", "medium", "high_av1", "youtube")

# A proxy is never uploaded. `low_lrv` is made from the light copies of the
# cameras, by the jobs rather than by hand.
PROXY_PRESETS = ("low", "medium", "high_av1", "low_lrv")

# The preset that comes with a "YouTube master" next to the high render.
YOUTUBE_PRESET = "youtube"

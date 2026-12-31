"""The YouTube metadata of a game: made, or attached to its render, when needed."""

from __future__ import annotations

import random
from typing import TYPE_CHECKING

from core.models.media import VideoMetadata

if TYPE_CHECKING:
    from core.models.game import Game


def ensure_game_metadata(game: Game) -> tuple[str, VideoMetadata | None, str]:
    """Give the game its metadata, with its render and its thumbnail.

    Returns `(outcome, metadata, reason)`. The outcome is `present` (already
    there, with its render), `attached` (made earlier, now given the render),
    `created`, or `skipped`: then `metadata` is None and `reason` says why.
    """
    tournament = game.tournament
    metadata = game.video_metadata
    if metadata is not None and metadata.video is not None:
        return "present", metadata, ""
    if tournament is None:
        return "skipped", None, "no tournament"
    if metadata is None and (game.team1 is None or game.team2 is None):
        return "skipped", None, "teams not set"
    render = game.publishable_render()
    if render is None:
        return "skipped", None, "no youtube or high render"

    if metadata is None:
        # An orphan of that name, made before games had one: adopt it.
        metadata = VideoMetadata.objects.filter(
            tournament=tournament, name=game.name, game__isnull=True
        ).first()
        if metadata is not None:
            game.video_metadata = metadata
            game.save(update_fields=["video_metadata"])
    if metadata is not None:
        metadata.video = render
        metadata.save(update_fields=["video"])
        return "attached", metadata, ""

    # `game` is the reverse side of Game.video_metadata, which the stubs do not know.
    created = VideoMetadata.objects.create(  # type: ignore[misc]
        name=game.name,
        tournament=tournament,
        game=game,
        video=render,
        team1=game.team1,
        team2=game.team2,
        time_code=random.random(),
    )
    created.generate_miniature()
    return "created", created, ""

"""Core models package.

Django registers an app's models by importing ``<app>.models``. With the models
split across this package, that import has to pull them in explicitly —
otherwise nothing registers them at app-loading time and they only arrive as a
side effect of something else importing them, in practice ``core/admin.py``
through the admin's autodiscovery. Any entry point that does not go through the
admin then meets half-built relations, with errors like "Related model
'core.Tournament' cannot be resolved" or "Cannot find 'cuts' on Game object".

Alphabetical order is enough here: no two of these modules import each other
at module level, so Python resolves the chain on its own.
"""

from __future__ import annotations

from core.models.card import (
    CardImport,
    CardTake,
    GameProposal,
    SplitPreview,
    TakeAnalysis,
)
from core.models.cut import Cut
from core.models.disk_check import DiskCheck, RushUpload, TournamentFile
from core.models.game import Game
from core.models.job_log import JobLog
from core.models.media import (
    TmpImage,
    VideoMetadata,
    YTApiCall,
    YTChannel,
    YTVideo,
)
from core.models.render_queue.base import RenderQueueItemBase
from core.models.render_queue.ffmpeg import (
    RenderQueueItemArchive,
    RenderQueueItemCut,
    RenderQueueItemFFMPEG,
    RenderQueueItemProxy,
)
from core.models.render_queue.gen_cut import RenderQueueItemGenCut
from core.models.render_queue.upload import RenderQueueItemYouTubeUpload
from core.models.tournament import Team, Tournament
from core.models.video import Video, VideoFile
from core.models.worker import Worker

__all__ = [
    "CardImport",
    "CardTake",
    "Cut",
    "DiskCheck",
    "GameProposal",
    "Game",
    "JobLog",
    "RenderQueueItemArchive",
    "RenderQueueItemBase",
    "RenderQueueItemCut",
    "RenderQueueItemFFMPEG",
    "RenderQueueItemGenCut",
    "RenderQueueItemProxy",
    "RenderQueueItemYouTubeUpload",
    "RushUpload",
    "Team",
    "SplitPreview",
    "TakeAnalysis",
    "TournamentFile",
    "TmpImage",
    "Tournament",
    "Video",
    "VideoFile",
    "VideoMetadata",
    "Worker",
    "YTApiCall",
    "YTChannel",
    "YTVideo",
]

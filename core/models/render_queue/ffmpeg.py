"""FFmpeg-backed render queue items: shared encoder logic + Cut/Proxy jobs."""

from __future__ import annotations

import contextlib
import functools
import json
import logging
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from django.db import models
from django.utils.translation import gettext_lazy

from core.models.render_queue.base import RenderQueueItemBase
from core.models.video import VideoFile
from edit_game import settings
from jugger_video_manipulation.cut_json_parser import (
    CutJsonParser,
    with_false_starts,
)
from jugger_video_manipulation.ffmpeg_utils import (
    CudaUse,
    ExtraInputs,
    FilterComplexBuilder,
    Trim,
    ffmpeg_command_builder,
    get_fps,
    input_indices,
    probe_frame_counts,
    shift_points,
    trimmed_frame_count,
    write_chapters_metadata,
)
from jugger_video_manipulation.overlay_pipeline import OverlayPlan
from jugger_video_manipulation.scoreboard import (
    CROSSFADE_SECONDS,
    TAIL_SECONDS,
    Timing,
    extend_last,
)
from jugger_video_manipulation.stabilise import (
    detect_command,
    gyro_source,
    kept_points,
    transform_filters,
    write_gyro_paths,
    wrote_from_gyro,
)

if TYPE_CHECKING:
    from jugger_video_manipulation.cut_json_parser import Display, Point
    from jugger_video_manipulation.stabilise import GyroSource


logger = logging.getLogger(__name__)

#: Where bare cut renders go, in the auto-edit cache.
BARE_RENDERS_DIR = "fidelity_renders"


def bare_render_path(cut_pk: int, preset: str) -> Path:
    """Return where the bare render of a cut in a preset is written."""
    from core.utils.autoedit import autoedit_paths

    return autoedit_paths().root / BARE_RENDERS_DIR / f"cut_{cut_pk}_{preset}.mp4"


@functools.cache
def _cuda_device_initialises(ffmpeg_path: str) -> bool:
    """Run a no-op ffmpeg whose only job is to create a CUDA device.

    Decodes nothing (`-frames:v 0`), so it costs a process spawn and answers
    the one question that matters: does CUDA come up on this machine, now.

    Cached per process: `_is_cuda_available` is consulted several times per
    queued job, and a driver that starts or stops working takes a reboot --
    which restarts the worker, and re-probes.
    """
    try:
        result = subprocess.run(
            [
                ffmpeg_path,
                "-hide_banner",
                "-loglevel",
                "error",
                "-init_hw_device",
                "cuda:0",
                "-f",
                "lavfi",
                "-i",
                "nullsrc",
                "-frames:v",
                "0",
                "-f",
                "null",
                "-",
            ],
            check=False,
            capture_output=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return False

    return result.returncode == 0


#: How far apart, in seconds, the picture and the sound of a render, or a
#: render and the footage it should hold, may end before it is refused.
STREAM_LENGTH_TOLERANCE = 2.0


def _stream_seconds(stream: dict[str, Any]) -> float | None:
    """Return how long a probed stream lasts, None when ffprobe does not say."""
    try:
        return float(stream["duration"])
    except (KeyError, TypeError, ValueError):
        return None


class RenderQueueItemFFMPEG(RenderQueueItemBase):
    """Concrete base for ffmpeg-driven jobs; treat `build_command` as abstract."""

    #: NVENC only honours `-cq` under VBR with a ceiling well above what the
    #: quality needs: left to its default, the rate stays pinned near 16 Mb/s
    #: whatever `-cq` asks for.
    NVENC_CQ_ARGS: ClassVar[list[str]] = [
        "-rc",
        "vbr",
        "-b:v",
        "0",
        "-maxrate",
        "200M",
        "-bufsize",
        "400M",
    ]

    #: The height a YouTube upload is brought up to: YouTube gives a 4K
    #: upload more bitrate and its VP9/AV1 encodes, and a 1080p viewer gets a
    #: better stream out of it too.
    YOUTUBE_HEIGHT = 2160

    #: What YouTube asks of an upload: a keyframe every half second, two
    #: B-frames, 4:2:0, and AAC at 384k in 48 kHz.
    YOUTUBE_GOP_ARGS: ClassVar[list[str]] = [
        "-force_key_frames",
        "expr:gte(t,n_forced*0.5)",
        "-bf",
        "2",
        "-pix_fmt",
        "yuv420p",
    ]
    YOUTUBE_AUDIO_ARGS: ClassVar[list[str]] = [
        "-c:a",
        "aac",
        "-b:a",
        "384k",
        "-ar",
        "48000",
    ]

    #: `youtube` has no entry here on purpose, so it always falls back to its
    #: x264 args: measured on 4K rushes, NVENC HEVC matched x264 in fidelity
    #: and speed, for files 20 to 65% heavier.
    PRESET_ARGS_GPU: ClassVar[dict[str, dict[str, list[str]]]] = {
        "low": {
            "scale": ["854", "-2"],
            "video": [
                "-c:v",
                "h264_nvenc",
                "-cq",
                "35",
                "-preset",
                "p4",
                *NVENC_CQ_ARGS,
            ],
            "audio": ["-c:a", "aac", "-b:a", "96k"],
        },
        # From the light copies (768x432 H.264), at their own size: scaling
        # them up to `low`'s 854 made the encode 40 % longer for nothing.
        # The fastest NVENC preset and a strong compression, measured on a
        # GoPro take: 58x real time, ~310 kbit/s (`low` from the rushes: 16x,
        # ~460 kbit/s).
        "low_lrv": {
            "video": [
                "-c:v",
                "h264_nvenc",
                "-cq",
                "40",
                "-preset",
                "p1",
                *NVENC_CQ_ARGS,
            ],
            "audio": ["-c:a", "aac", "-b:a", "96k"],
        },
        "medium": {
            "scale": ["1280", "-2"],
            "video": [
                "-c:v",
                "hevc_nvenc",
                "-cq",
                "32",
                "-preset",
                "p4",
                *NVENC_CQ_ARGS,
            ],
            "audio": ["-c:a", "aac", "-b:a", "192k"],
        },
        "high": {
            "video": [
                "-c:v",
                "hevc_nvenc",
                "-cq",
                "18",
                "-preset",
                "p4",
                *NVENC_CQ_ARGS,
            ],
            "audio": ["-c:a", "aac", "-b:a", "192k"],
        },
    }
    PRESET_ARGS_CPU: ClassVar[dict[str, dict[str, list[str]]]] = {
        "low": {
            "scale": ["640", "-2"],
            "video": ["-c:v", "libx264", "-preset", "veryfast", "-crf", "35"],
            "audio": ["-c:a", "aac", "-b:a", "96k"],
        },
        "medium": {
            "video": ["-c:v", "libx264", "-preset", "medium", "-crf", "23"],
            "audio": ["-c:a", "aac", "-b:a", "192k"],
        },
        "high": {
            "video": ["-c:v", "libx264", "-preset", "slow", "-crf", "20"],
            "audio": ["-c:a", "aac", "-b:a", "192k"],
        },
        "low_lrv": {
            "video": ["-c:v", "libx264", "-preset", "veryfast", "-crf", "35"],
            "audio": ["-c:a", "aac", "-b:a", "96k"],
        },
        "low_av1": {
            "scale": ["854", "-2"],
            "video": ["-c:v", "libsvtav1", "-crf", "61", "-preset", "6"],
            "audio": ["-c:a", "aac", "-b:a", "96k"],
        },
        "medium_av1": {
            "video": ["-c:v", "libsvtav1", "-crf", "55", "-preset", "6"],
            "audio": ["-c:a", "aac", "-b:a", "160k"],
        },
        "high_av1": {
            "video": ["-c:v", "libsvtav1", "-crf", "24", "-preset", "6"],
            "audio": ["-c:a", "aac", "-b:a", "192k"],
        },
        "youtube": {
            "scale": ["-2", str(YOUTUBE_HEIGHT)],
            # Bringing 1080p up to 4K: lanczos keeps the edges sharper than
            # the default bicubic.
            "scale_flags": ["lanczos"],
            "video": [
                "-c:v",
                "libx264",
                "-preset",
                "medium",
                "-crf",
                "16",
                "-profile:v",
                "high",
                *YOUTUBE_GOP_ARGS,
            ],
            "audio": YOUTUBE_AUDIO_ARGS,
        },
    }

    preset = models.CharField(max_length=10, default="medium")
    output_filename = models.CharField(max_length=255, blank=True, default="")
    command = models.TextField(blank=True, default="")
    tmp_concat_file = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        """Model metadata."""

        db_table = "game_edit_render_queue_ffmpeg"

    @staticmethod
    @functools.lru_cache(maxsize=1024)
    def _probe_video_stream_entry(file_path: Path, entry: str) -> str | None:
        """Return one `stream=<entry>` value of the first video stream.

        Cached: a media file's resolution does not change under us, and
        previewing a queue page probes every source of every pending item.

        Only the first line is kept, and that matters: a GoPro MP4 exposes two
        groups of streams, so `-select_streams v:0` matches twice and ffprobe
        prints the value once per match. Reading the whole output gave
        the height twice over, which `int()` refused, so it came back as an unknown
        height, which silently skipped the downscale — leaving 4K archives at
        40 GB an hour.

        None when ffprobe can't read the file or reports nothing.
        """
        try:
            result = subprocess.run(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-select_streams",
                    "v:0",
                    "-show_entries",
                    f"stream={entry}",
                    "-of",
                    "default=noprint_wrappers=1:nokey=1",
                    str(file_path),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
        except (subprocess.CalledProcessError, OSError):
            return None

        for line in result.stdout.splitlines():
            value = line.strip()
            if value:
                return value
        return None

    @classmethod
    def _source_has_av1_video(cls, file_path: Path) -> bool:
        """Return True when the source file contains an AV1 video stream."""
        codec_name = cls._probe_video_stream_entry(file_path, "codec_name")
        return codec_name is not None and codec_name.lower() == "av1"

    @classmethod
    def _source_video_height(cls, file_path: Path) -> int | None:
        """Return the height of the first video stream, None when unreadable."""
        height = cls._probe_video_stream_entry(file_path, "height")
        if height is None:
            return None
        try:
            return int(height)
        except ValueError:
            return None

    def _can_use_cuda_for_decode(self, source_files: list[Path]) -> bool:
        """Return True when CUDA can safely be used for decoding all sources."""
        if not self._is_cuda_available():
            return False

        return not any(
            self._source_has_av1_video(source_file) for source_file in source_files
        )

    def _can_use_cuda_for_encode(self) -> bool:
        """Return True when CUDA can be used for NVENC encoding."""
        return self._is_cuda_available()

    @staticmethod
    def _is_cuda_available() -> bool:
        """Tell whether CUDA can actually be initialised right now.

        `ffmpeg -hwaccels` only lists what the binary was *built* with, so it
        keeps reporting cuda long after the driver stopped working — after an
        NVIDIA upgrade without a reboot, for instance, where the kernel module
        and the userspace libraries disagree. Trusting it makes the render
        fail outright with CUDA_ERROR_SYSTEM_DRIVER_MISMATCH; actually
        creating a device is the only answer that matches what ffmpeg will do
        during the render, and it lets the job fall back to CPU decoding.
        """
        ffmpeg_path = shutil.which("ffmpeg")
        if not ffmpeg_path:
            return False
        return _cuda_device_initialises(ffmpeg_path)

    @property
    def command_parameters(self) -> str:
        """Return the command stored on the job.

        Built when the job is created and again when it is launched by hand
        (`refresh_command`), then for real when it runs. A job waiting while
        its game, its cut or the code changes shows the command of its last
        build, until one of those.
        """
        return self.command

    def preview_command(self) -> str:
        """Build the command the job would run now, touching nothing.

        Built against the stored output filename rather than
        `final_output_path`, which creates rows and touches the disk. Empty
        when it cannot be built, its rushes missing for instance: running it
        will say why.
        """
        try:
            return " ".join(
                self.build_command(
                    output_file=Path(self.output_filename or "output.mp4")
                )
            )
        except Exception:
            logger.info("No command preview for job %s", self.pk, exc_info=True)
            return ""

    def refresh_command(self) -> None:
        """Store the command the job would run now."""
        self.command = self.preview_command()
        self.save(update_fields=["command"])

    @property
    def metadata(self) -> str:
        """Return metadata for this queue item, if any."""
        return self.preset

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Fill output_filename when missing, and a new job's command.

        The command is built once the job has its id, so that the list of the
        queue can show it without building it.
        """
        if not self.output_filename:
            with contextlib.suppress(Exception):
                self.output_filename = self.final_output_path.name
        adding = self._state.adding
        super().save(*args, **kwargs)
        if adding and not self.command:
            self.refresh_command()

    @property
    def final_output_path(self) -> Path:
        """Return the final path where the rendered file must be written."""
        raise NotImplementedError("Use a concrete ffmpeg queue item type.")

    def build_command(
        self,
        chapter_metadata_tmp_path: Path | None = None,
        output_file: Path | None = None,
        overlay_dir: Path | None = None,
    ) -> list[str]:
        """Build the ffmpeg command for this queue item.

        `overlay_dir` is where a job may write the images it composites.
        Passing None means "do not write anything", which is what a preview
        needs.
        """
        raise NotImplementedError("Use a concrete ffmpeg queue item type.")

    def _before_render(self, work_dir: Path) -> None:
        """Do what the render needs done before its command can run.

        Nothing by default. `work_dir` is the directory `build_command` then
        receives as `overlay_dir`, so what is written here is found there.

        Not `_prepare`: Django's model metaclass already calls a classmethod
        of that name while it builds the class.
        """
        _ = work_dir

    def _execute(self) -> None:
        """Build the ffmpeg command, persist it, then run it."""
        tmp_dir = Path(Path(settings.BASE_DIR) / "tmp")
        tmp_dir.mkdir(parents=True, exist_ok=True)

        tmp_output_path = tmp_dir / f"{uuid.uuid4()}.mp4"
        work_dir = tmp_dir / f"overlays-{uuid.uuid4().hex}"

        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".txt", delete=False
        ) as template_file:
            metadata_path = Path(template_file.name)

        try:
            with self.timed("prepare"):
                self._before_render(work_dir)
                command = self.build_command(
                    chapter_metadata_tmp_path=metadata_path,
                    output_file=tmp_output_path,
                    overlay_dir=work_dir,
                )

                update_fields: list[str] = ["command"]
                if self.output_filename:
                    update_fields.append("output_filename")
                self.command = " ".join(command)
                self.save(update_fields=update_fields)
                self.__dict__["_command_args"] = command

            with self.timed("run"):
                self._run_subprocess(command)

            with self.timed("check"):
                actual_metadata = self._probe_file(tmp_output_path)
                self.__dict__["_output_probe"] = actual_metadata
                self.__dict__["_output_size"] = tmp_output_path.stat().st_size
                expected_metadata = self._expected_metadata()

                validation_errors = self._validation_errors(actual_metadata)
                if validation_errors:
                    raise ValueError(
                        f"expected : {expected_metadata}... got {actual_metadata}. "
                        f"Validation errors: {', '.join(validation_errors)}"
                    )

            # Delivering: resolving the destination (which reads the file
            # already there), then copying onto it.
            with self.timed("deliver"):
                final_path = self.final_output_path
                final_path.parent.mkdir(parents=True, exist_ok=True)

                self._move_into_place(tmp_output_path, final_path)
                # The pages read the recorded disk state, not the disk.
                VideoFile.record_written(final_path)

        finally:
            metadata_path.unlink(missing_ok=True)
            tmp_output_path.unlink(missing_ok=True)
            # The overlay images and the camera paths are only read by this
            # render, and the paths run to megabytes per minute of footage.
            shutil.rmtree(work_dir, ignore_errors=True)

    def _log_source_files(self) -> list[Path]:
        """Return the files this job encodes from, for the job log."""
        get_source_files = getattr(self, "get_source_files", None)
        return list(get_source_files()) if get_source_files else []

    def log_details(self) -> dict[str, Any]:
        """Return the preset, the encoding settings, the source and the output.

        The command is the one the run built; a job that failed before
        building it falls back to the stored one.
        """
        from core.models.job_log import (
            encoding_settings,
            output_summary,
            source_summary,
        )

        command = self.__dict__.get("_command_args") or self.command.split()
        details: dict[str, Any] = {
            "preset": self.preset,
            "command": " ".join(command),
            **encoding_settings(command),
        }
        try:
            sources = self._log_source_files()
        except Exception:  # a source gone missing is no reason to lose the log
            sources = []
        details |= source_summary(sources)
        details |= output_summary(self.__dict__.get("_output_probe"))
        if self.__dict__.get("_output_size") is not None:
            details["output_size"] = self.__dict__["_output_size"]
        return details

    @staticmethod
    def _move_into_place(tmp_path: Path, final_path: Path) -> None:
        """Move the rendered file to its final path.

        tmp_path and final_path can live on different filesystems (e.g. a
        local tmp dir and a network mount), so a plain rename isn't possible.
        Instead, copy to a staging file in final_path's own directory, then
        atomically rename it over final_path. This never truncates/opens
        final_path itself, so an existing file there (e.g. still open for
        reading elsewhere) is only ever swapped out atomically, never
        corrupted mid-write.
        """
        staging_path = final_path.with_name(
            f".{final_path.name}.tmp-{uuid.uuid4().hex}"
        )
        try:
            shutil.copyfile(str(tmp_path), str(staging_path))
            staging_path.replace(final_path)
        finally:
            staging_path.unlink(missing_ok=True)

    def _probe_file(self, file_path: Path) -> Any:
        """Return ffprobe metadata as a dict."""
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-print_format",
                "json",
                "-show_format",
                "-show_streams",
                str(file_path),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        return json.loads(result.stdout)

    def _expected_metadata(self) -> dict[str, str]:
        """Return the expected metadata for the generated file."""
        return {
            "preset": self.preset,
        }

    def _validation_errors(self, actual_metadata: dict[str, Any]) -> list[str]:
        """Return the list of validation errors for the generated file."""
        errors: list[str] = []
        minimal_clip_lengh = 5
        format_info = actual_metadata.get("format") or {}
        streams = actual_metadata.get("streams") or []

        format_name = str(format_info.get("format_name", "")).lower()
        if "mp4" not in format_name:
            errors.append(f"expected the mp4 format, got {format_name or 'unknown'}")

        try:
            duration = float(format_info.get("duration", 0))
        except (TypeError, ValueError):
            duration = 0
        if duration <= minimal_clip_lengh:
            errors.append(f"expected duration > 5 s, got {duration} s")

        has_video = any(stream.get("codec_type") == "video" for stream in streams)
        has_audio = any(stream.get("codec_type") == "audio" for stream in streams)

        if not has_video:
            errors.append("no video stream found")
        if not has_audio:
            errors.append("no audio stream found")

        # A picture that stops while the sound goes on: an encoder that gave
        # up halfway leaves a file of the right length that ffprobe reads
        # without a complaint (an archive once froze at 17 min of 60).
        lengths = {
            stream.get("codec_type"): _stream_seconds(stream) for stream in streams
        }
        video, audio = lengths.get("video"), lengths.get("audio")
        if (
            video is not None
            and audio is not None
            and abs(video - audio) > (STREAM_LENGTH_TOLERANCE)
        ):
            errors.append(f"{video:.1f} s of picture for {audio:.1f} s of sound")

        return errors

    def _preset_args(
        self, source_files: list[Path] | None = None
    ) -> dict[str, list[str]]:
        """Return ffmpeg args for the selected preset.

        `source_files` lets the args adapt to what is about to be encoded: the
        YouTube preset only ever scales up, so sources already at
        :attr:`YOUTUBE_HEIGHT` or taller keep their resolution.
        """
        default_preset_cpu = next(iter(self.PRESET_ARGS_CPU.keys()))
        cpu_preset_args = self.PRESET_ARGS_CPU.get(
            self.preset,
            self.PRESET_ARGS_CPU[default_preset_cpu],
        )

        preset_args = cpu_preset_args
        if self._is_cuda_available():
            preset_args = self.PRESET_ARGS_GPU.get(self.preset, cpu_preset_args)

        tallest = self._tallest_source_height(source_files)
        if (
            self.preset == "youtube"
            and tallest is not None
            and tallest >= self.YOUTUBE_HEIGHT
        ):
            return {key: args for key, args in preset_args.items() if key != "scale"}
        return preset_args

    @classmethod
    def _tallest_source_height(cls, source_files: list[Path] | None) -> int | None:
        """Return the height of the tallest source, None when none is readable.

        The tallest source decides: the inputs are concatenated into a single
        output, so they are all encoded at that resolution anyway.
        """
        heights = [
            height
            for height in (
                cls._source_video_height(source_file)
                for source_file in source_files or []
            )
            if height is not None
        ]
        return max(heights, default=None)

    def delete(
        self,
        using: Any | None = None,
        keep_parents: bool = False,  # noqa: FBT001, FBT002
    ) -> tuple[int, dict[str, int]]:
        """Delete the queue item and its tmp concat file, if any."""
        if self.tmp_concat_file:
            concat_path = Path(self.tmp_concat_file)
            with contextlib.suppress(OSError):
                concat_path.unlink()
        return super().delete(using=using, keep_parents=keep_parents)


class RenderQueueItemCut(RenderQueueItemFFMPEG):
    """Queue item for cut renders."""

    #: How long one point dissolves into the next, and the opening card into
    #: the match. The picture, the scoreboard and the chapters are all placed
    #: from this one number, so it is read from a single place.
    CROSSFADE_SECONDS: ClassVar[float] = CROSSFADE_SECONDS

    #: How long the render keeps running once the last point is over: the
    #: video goes on, the overlay stays, and the board shows the result.
    TAIL_SECONDS: ClassVar[float] = TAIL_SECONDS

    cut = models.ForeignKey("core.Cut", on_delete=models.CASCADE)
    bare = models.BooleanField(
        default=False,
        help_text=gettext_lazy(
            "Test render: without overlay, intro card or stabilisation, "
            "written outside the cut's files. It is used to measure the "
            "encoding against the rushes, frame by frame."
        ),
    )

    class Meta:
        """Model metadata."""

        db_table = "game_edit_render_queue_cut"

    def _log_source_files(self) -> list[Path]:
        """Return the game footage this cut is rendered from."""
        return self.cut.game.get_source_files()

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Ensure the job type matches cut renders."""
        self.job_type = self.JobType.CUT_RENDER
        super().save(*args, **kwargs)

    @property
    def final_output_path(self) -> Path:
        """Return the final output path for this cut render.

        A bare render is not the cut's video: it is written in the auto-edit
        cache, where `encoding_fidelity` finds it, and leaves the cut's own
        files alone.
        """
        if self.bare:
            return bare_render_path(self.cut_id, self.preset)
        self.cut.ensure_video()
        video = self.cut.rendered_video

        video_file, _ = VideoFile.objects.get_or_create(
            video=video,
            quality=self.preset,
            format=VideoFile.Format.MP4,
        )
        final_path = video_file.expected_path()
        video_file.set_real_path(final_path)
        return final_path

    def build_command(
        self,
        chapter_metadata_tmp_path: Path | None = None,
        output_file: Path | None = None,
        overlay_dir: Path | None = None,
    ) -> list[str]:
        """Build the ffmpeg command for cut renders.

        First concatenate the input files
        Second split the concatenated file into in-out segments
        Last encode the split file with the selected preset.

        Args:
            chapter_metadata_tmp_path: Path to the temporary metadata file, if any.
            output_file: Path to the output file, if any.
            overlay_dir: where to write the overlay images. None means write
                nothing, which is what a preview needs.

        Return:
            The ffmpeg command for subprocess.
        """
        game = self.cut.game
        out_file = output_file or self.final_output_path
        out_file.parent.mkdir(parents=True, exist_ok=True)

        points, overlays, display = CutJsonParser(self.cut.json_file.path).parse_all()

        source_files = game.get_source_files()
        nb_files = len(source_files)
        # The points count from the game's start: rushes holding more than
        # the game are cut to it, so that frame 0 is where the game begins.
        trim = game.trim_for(source_files)

        preset_args = self._preset_args(source_files)

        fps = get_fps(source_files[0])
        points = with_false_starts(points, overlays, fps)

        timing = self._timing(points, fps, source_files, display, trim)
        # The picture plays the tail as part of the last point's shot; the
        # overlays get the points as edited, and place the tail themselves.
        video_points = extend_last(points, timing.tail_frames)

        # A preview writes nothing, so it has no camera paths to read: it
        # shows the command without the correction, as it does the overlays.
        video_filters = None
        if self._stabilises(display) and overlay_dir is not None:
            directory = self._stabilise_dir(overlay_dir)
            video_filters = transform_filters(
                video_points,
                directory,
                fps=fps,
                from_gyro=wrote_from_gyro(directory),
            )

        scale = preset_args.get("scale")
        plan = self._overlay_plan(overlay_dir, source_files, scale, fps, timing)
        intro = plan.intro
        intro_start = intro.source_start if intro is not None else None

        filter_complex = FilterComplexBuilder(nb_files)
        filter_complex.filter_concat(filter_complex.inputs_v, filter_complex.inputs_a)
        # The footage behind the opening card comes from before the first
        # point: it needs its own copy of the rushes, taken before the points
        # are cut out of them.
        intro_streams = (
            filter_complex.filter_branch() if intro_start is not None else None
        )
        filter_complex.filter_cut(
            fps, video_points, timing.crossfade, video_filters=video_filters
        )

        if scale:
            w, h = scale
            filter_complex.filter_scale(w, h, *preset_args.get("scale_flags", []))

        if chapter_metadata_tmp_path:
            write_chapters_metadata(
                points=video_points,
                metadata_path=chapter_metadata_tmp_path,
                fps=fps,
                crossfade=timing.crossfade,
                offset=plan.offset,
            )

        # A still card needs silence to stand in for its sound; footage
        # brings its own.
        still_intro = intro is not None and intro_start is None
        indices = input_indices(
            nb_files,
            has_metadata=chapter_metadata_tmp_path is not None,
            has_silence=still_intro,
        )
        if intro is not None and intro_streams is not None and intro_start is not None:
            filter_complex.filter_intro_video(
                intro_streams,
                card_index=indices.first_overlay,
                start_frame=intro_start,
                duration=intro.duration,
                fade=intro.fade,
                fps=fps,
                size=self._render_size(source_files[0], scale),
            )
        elif intro is not None and indices.silence is not None:
            filter_complex.filter_intro(
                card_index=indices.first_overlay,
                silence_index=indices.silence,
                duration=intro.duration,
                fps=fps,
                size=self._render_size(source_files[0], scale),
                fade=intro.fade,
            )
        filter_complex.filter_overlay(plan.overlay_arguments(indices.first_overlay))
        filter_complex.filter_tv_range()
        # Always last: the graph's output must carry the frame rate,
        # otherwise the encoder does not know which bitrate to aim at.
        filter_complex.filter_fps(fps)

        cmd = ffmpeg_command_builder(
            filter_complex=filter_complex,
            input_files=source_files,
            output_file=out_file,
            chapter_metadata_path=chapter_metadata_tmp_path,
            preset_args=preset_args,
            extras=ExtraInputs(
                overlays=plan.files(),
                silence_seconds=plan.total_seconds() if still_intro else None,
            ),
            cuda=CudaUse(
                decode=self._can_use_cuda_for_decode(source_files),
                encode=self._can_use_cuda_for_encode(),
            ),
            trim=trim,
        )
        self.command = " ".join(cmd)
        return cmd

    def _timing(
        self,
        points: list[Point],
        fps: float,
        source_files: list[Path],
        display: Display,
        trim: Trim | None = None,
    ) -> Timing:
        """Return the transitions and the tail this render plays.

        The tail is what the rushes hold after the last point, up to
        `TAIL_SECONDS`: a match filmed to its last second has less to give.
        When the rushes do not say how long they are, the whole tail is asked
        for — a trim past the end of the footage simply stops there. The tail
        is on unless the cut says `"tail": false`.
        """
        kept = kept_points(points)
        wants_tail = display.get("tail", True) is not False
        wanted = round(self.TAIL_SECONDS * fps) if kept and wants_tail else 0
        if wanted <= 0:
            return Timing(crossfade=self.CROSSFADE_SECONDS)
        try:
            held = trimmed_frame_count(
                probe_frame_counts(source_files), fps, trim or Trim()
            )
            remaining = held - int(kept[-1]["out"])
        except ValueError:
            remaining = wanted
        return Timing(
            crossfade=self.CROSSFADE_SECONDS,
            tail_frames=max(min(wanted, remaining), 0),
        )

    def _gyro_source(
        self, source_files: list[Path], frame_counts: list[int], fps: float
    ) -> GyroSource | None:
        """Return the camera's recorded orientation for this render, if any.

        The rushes carry it; an archive, rendered by ffmpeg, does not. For an
        archived game the rushes are read instead, as long as they are all on
        disk and hold exactly the frames the archive does — the same frames,
        so the same numbering for the points.
        """
        height = self._source_video_height(source_files[0]) or 1080
        gyro = gyro_source(source_files, frame_counts, height, fps)
        if gyro is not None:
            return gyro

        rushes = self.cut.game.get_source_files(force_rush=True)
        if rushes == source_files or not all(path.exists() for path in rushes):
            return None
        if not self.cut.game.rush_trim.is_whole:
            # The archive is only part of the rushes: their frames do not
            # line up with its numbering.
            return None
        try:
            rush_counts = probe_frame_counts(rushes)
        except ValueError:
            return None
        if sum(rush_counts) != sum(frame_counts):
            return None
        return gyro_source(rushes, rush_counts, height, fps)

    def _stabilises(self, display: Display) -> bool:
        """Tell whether this render steadies the picture: never a bare one."""
        return display.get("stabilise") is True and not self.bare

    @staticmethod
    def _stabilise_dir(work_dir: Path) -> Path:
        """Return where a render's camera paths are written and read."""
        return work_dir / "stabilise"

    def _before_render(self, work_dir: Path) -> None:
        """Measure the camera path of each kept point, when the cut asks.

        A pass of its own, run before the render: `vidstabtransform` needs the
        whole path of a point before it corrects its first frame. Only the
        kept points are read, each on its own and straight from the rush that
        holds it — never the whole game, never the rushes from their start.
        """
        points, overlays, display = CutJsonParser(self.cut.json_file.path).parse_all()
        if not self._stabilises(display):
            return

        game = self.cut.game
        source_files = game.get_source_files()
        trim = game.trim_for(source_files)
        fps = get_fps(source_files[0])
        points = with_false_starts(points, overlays, fps)
        if not kept_points(points):
            return
        directory = self._stabilise_dir(work_dir)
        directory.mkdir(parents=True, exist_ok=True)
        # The tail belongs to the last point's shot, so it is steadied with it.
        tail_frames = self._timing(points, fps, source_files, display, trim).tail_frames
        video_points = extend_last(points, tail_frames)
        # Each point is read straight from its rush, which counts from the
        # rush's start, not the game's.
        if trim.start > 0:
            video_points = shift_points(video_points, round(trim.start * fps))
        frame_counts = probe_frame_counts(source_files)

        gyro = self._gyro_source(source_files, frame_counts, fps)
        if gyro is not None:
            # The camera recorded where it pointed: nothing to analyse.
            logger.info("Stabilising cut %s: recorded orientation", self.cut_id)
            write_gyro_paths(video_points, directory, gyro)
            return

        logger.info("Stabilising cut %s: picture analysis", self.cut_id)
        command = detect_command(
            input_files=source_files,
            frame_counts=frame_counts,
            fps=fps,
            points=video_points,
            directory=directory,
            cuda_decode=self._can_use_cuda_for_decode(source_files),
        )
        self.command = " ".join(command)
        self.save(update_fields=["command"])
        self._run_subprocess(command)

    def _render_size(self, source: Path, scale: list[str] | None) -> tuple[int, int]:
        """Return the size this render comes out at."""
        from core.models.render_queue.overlay import render_size

        return render_size(source, scale)

    def _overlay_plan(
        self,
        overlay_dir: Path | None,
        source_files: list[Path],
        scale: list[str] | None,
        fps: float,
        timing: Timing | None = None,
    ) -> OverlayPlan:
        """Draw the overlays this cut asks for, or none at all.

        `overlay_dir` is None when the command is only being previewed, which
        must not write images: a queue page would otherwise redraw every board
        of every pending render. The preview then shows the command without
        them, and the render adds them.
        """
        from core.models.render_queue.overlay import plan_for

        if overlay_dir is None or self.bare:
            return OverlayPlan()
        return plan_for(
            self.cut,
            directory=overlay_dir,
            size=self._render_size(source_files[0], scale),
            fps=fps,
            timing=timing,
        )


class RenderQueueItemGameRender(RenderQueueItemFFMPEG):
    """Queue item for proxy renders."""

    game = models.ForeignKey("core.Game", on_delete=models.CASCADE)

    class Meta:
        """Model metadata."""

        abstract = True

    @property
    def final_output_path(self) -> Path:
        """Return the final output path for this cut render."""
        self.game.ensure_video()
        video = self.game.video_proxy
        video_file, _ = VideoFile.objects.get_or_create(
            video=video,
            quality=self.preset,
            format=VideoFile.Format.MP4,
        )
        final_path = video_file.expected_path()
        video_file.set_real_path(final_path)
        return final_path

    def get_source_files(self) -> list[Path]:
        """Return the source files to consider for encoding.

        If an archive video is set and exists, it will be used as the only source file.
        """
        return self.game.get_source_files()

    def _validation_errors(self, actual_metadata: dict[str, Any]) -> list[str]:
        """Also refuse a proxy or an archive that is not as long as the game.

        The game's length comes from its sources: the archive, or the rushes
        cut to the game. A source whose length cannot be read skips the check.
        """
        from core.utils.media_probe import media_info

        errors = super()._validation_errors(actual_metadata)
        sources = self.get_source_files()
        infos = media_info(sources)
        if not sources or not all(infos):
            return errors
        durations = [info.duration for info in infos if info is not None]
        trim = self.game.trim_for(sources)
        expected = (
            sum(durations) if trim.is_whole else self.game.segment_duration(durations)
        )
        try:
            got = float((actual_metadata.get("format") or {}).get("duration", 0))
        except (TypeError, ValueError):
            return errors
        if abs(got - expected) > STREAM_LENGTH_TOLERANCE:
            errors.append(f"{got:.1f} s long for a game of {expected:.1f} s")
        return errors

    def build_command(
        self,
        chapter_metadata_tmp_path: Path | None = None,
        output_file: Path | None = None,
        overlay_dir: Path | None = None,
    ) -> list[str]:
        """Build the ffmpeg command for proxy renders.

        Concatenate the source files and encode them with the selected preset.

        Args:
            chapter_metadata_tmp_path: Path to the temporary metadata file, if any.
            output_file: Path to the output file, if any.
            overlay_dir: ignored. A proxy carries no overlay: it exists to be
                scrubbed while editing, and a scoreboard drawn on it would be
                baked into every later render that reads from it.

        Returns:
            list of parameters arg for ffmpeg
        """
        _ = chapter_metadata_tmp_path, overlay_dir

        out_file = output_file or self.final_output_path
        out_file.parent.mkdir(parents=True, exist_ok=True)

        source_files = self.get_source_files()
        nb_files = len(source_files)

        preset_args = self._preset_args(source_files)

        filter_complex = FilterComplexBuilder(nb_files)
        filter_complex.filter_concat(filter_complex.inputs_v, filter_complex.inputs_a)

        scale = preset_args.get("scale")
        if scale:
            w, h = scale
            filter_complex.filter_scale(w, h, *preset_args.get("scale_flags", []))
        filter_complex.filter_tv_range()

        cmd = ffmpeg_command_builder(
            filter_complex=filter_complex,
            input_files=source_files,
            output_file=out_file,
            preset_args=preset_args,
            cuda=CudaUse(
                decode=self._can_use_cuda_for_decode(source_files),
                encode=self._can_use_cuda_for_encode(),
            ),
            # A game that is part of its rushes is encoded from its start to
            # its end only: its proxy and archive are the game.
            trim=self.game.trim_for(source_files),
        )

        self.command = " ".join(cmd)
        return cmd


class RenderQueueItemProxy(RenderQueueItemGameRender):
    """Queue item for proxy renders."""

    def get_source_files(self) -> list[Path]:
        """Return the rushes when they are all on disk, else the archive.

        A proxy is the footage the cuts are edited on: read from the rushes,
        it does not carry the archive's own losses on top of its own. A
        `low_lrv` proxy reads the camera's light copies instead.

        Raises:
            FileNotFoundError: a `low_lrv` proxy whose light copies are gone.
        """
        if self.preset == "low_lrv":
            from core.utils.card_games import lrv_paths

            paths = lrv_paths(self.game)
            if paths is None:
                raise FileNotFoundError(
                    "The .LRV copies of the game are no longer all there."
                )
            return paths
        return self.game.get_source_files(force_rush=True)

    class Meta:
        """Model metadata."""

        db_table = "game_edit_render_queue_proxy"

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Ensure the job type matches proxy renders."""
        self.job_type = self.JobType.GAME_PROXY
        super().save(*args, **kwargs)

    @property
    def final_output_path(self) -> Path:
        """Return the final output path for this proxy render."""
        self.game.ensure_video()
        video = self.game.video_proxy
        video_file, _ = VideoFile.objects.get_or_create(
            video=video,
            quality=self.preset,
            format=VideoFile.Format.MP4,
        )
        final_path = video_file.expected_path()
        video_file.set_real_path(final_path)
        return final_path


class RenderQueueItemArchive(RenderQueueItemGameRender):
    """Queue item for archive renders."""

    DEFAULT_PRESET = "archive"

    PRESET_ARGS_GPU: ClassVar[dict[str, dict[str, list[str]]]] = {}

    #: Archives are encoded at a constant bitrate, whatever the source:
    #: 64 MB per minute with the audio, about 1/7 of a 60 Mbit/s GoPro rush.
    #: A CRF kept the quality steady but not the size, which ranged from 17
    #: to 263 MB/min with the content, some archives nearly as big as their
    #: sources. Measured on 29 games, this bitrate gives a mean VMAF of ~92
    #: against the rushes (CRF 28: ~93), down to ~85 on the hardest ones.
    VIDEO_KBPS = 8341
    AUDIO_KBPS = 192

    #: ... but never more than this share of the sources' own video bitrate.
    #: The fixed rate suits 60 Mbit/s GoPro rushes; on a source already at
    #: 4 Mbit/s of HEVC it made an archive twice as big as its rushes. AV1
    #: holds the picture of HEVC at a lower rate, so a share under 1 is enough.
    SOURCE_BITRATE_SHARE = 0.7

    PRESET_ARGS_CPU: ClassVar[dict[str, dict[str, list[str]]]] = {
        "archive": {
            "video": [
                "-c:v",
                "libsvtav1",
                "-b:v",
                f"{VIDEO_KBPS}k",
                "-preset",
                "6",
            ],
            "audio": ["-c:a", "aac", "-b:a", f"{AUDIO_KBPS}k"],
        },
    }

    #: Archives are normalised to 1080p: a taller source is downscaled, at
    #: the same bitrate. Keeping 4K would spread it over 4 times the pixels
    #: for detail the cut renders never use.
    MAX_SOURCE_HEIGHT = 1080

    def _preset_args(
        self, source_files: list[Path] | None = None
    ) -> dict[str, list[str]]:
        """Return CPU-only ffmpeg args for archive presets.

        Sources taller than :attr:`MAX_SOURCE_HEIGHT` are downscaled to it.
        """
        preset_args = self.PRESET_ARGS_CPU.get(
            self.preset,
            self.PRESET_ARGS_CPU[self.DEFAULT_PRESET],
        )

        preset_args = self._capped_to_sources(preset_args, source_files)

        if not self._sources_need_downscale(source_files):
            return preset_args

        return {
            **preset_args,
            # Height-driven so a non-16:9 source is capped the same way.
            "scale": ["-2", str(self.MAX_SOURCE_HEIGHT)],
        }

    @classmethod
    def _capped_to_sources(
        cls, preset_args: dict[str, list[str]], source_files: list[Path] | None
    ) -> dict[str, list[str]]:
        """Lower the video bitrate when the sources are lighter than it.

        Unreadable bitrates leave the preset's own rate.
        """
        rates = [
            rate
            for rate in (cls._source_video_kbps(f) for f in source_files or [])
            if rate is not None
        ]
        if not rates or "video" not in preset_args:
            return preset_args
        cap = int(cls.SOURCE_BITRATE_SHARE * sum(rates) / len(rates))
        if cap >= cls.VIDEO_KBPS:
            return preset_args
        video = list(preset_args["video"])
        video[video.index("-b:v") + 1] = f"{max(cap, 1)}k"
        return {**preset_args, "video": video}

    @classmethod
    def _source_video_kbps(cls, file_path: Path) -> float | None:
        """Return the bitrate of the first video stream in kbit/s, if known."""
        value = cls._probe_video_stream_entry(file_path, "bit_rate")
        try:
            return int(value) / 1000 if value else None
        except ValueError:
            return None

    @classmethod
    def _sources_need_downscale(cls, source_files: list[Path] | None) -> bool:
        """Tell whether the sources are taller than the archive target.

        An unreadable source is treated as not needing a downscale, which
        keeps the preset's own args rather than guessing.
        """
        tallest = cls._tallest_source_height(source_files)
        return tallest is not None and tallest > cls.MAX_SOURCE_HEIGHT

    class Meta:
        """Model metadata."""

        db_table = "game_edit_render_queue_archive"

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Set archive default preset when no preset is explicitly provided."""
        if not args and "preset" not in kwargs:
            kwargs["preset"] = self.DEFAULT_PRESET
        super().__init__(*args, **kwargs)

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Ensure the job type matches archive renders."""
        self.job_type = self.JobType.GAME_ARCHIVE

        super().save(*args, **kwargs)

    def get_source_files(self) -> list[Path]:
        """Return the source files to consider for encoding.

        Only the rushes: an archive is never encoded from the archive, which
        would lose quality for nothing.

        Raises:
            FileNotFoundError: a rush is not on disk.
        """
        if not self.game.has_rushes_on_disk():
            raise FileNotFoundError(
                f"Game {self.game.pk}: the rushes are not all on disk, "
                "an archive is only encoded from them."
            )
        return self.game.rush_files()

    @property
    def final_output_path(self) -> Path:
        """Return the final output path for this archive render."""
        self.game.ensure_archive_video()
        video = self.game.ensure_archive_video()
        video_file, _ = VideoFile.objects.get_or_create(
            video=video,
            quality=self.preset,
            format=VideoFile.Format.MP4,
        )
        final_path = video_file.expected_path()
        video_file.set_real_path(final_path)
        return final_path

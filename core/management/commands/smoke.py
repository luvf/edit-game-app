"""Run every kind of job once, on a small generated game, and check the files.

For a deployer, and for the CI: it tells that the workers, ffmpeg, the graphics
card and the model really work together, which the unit tests cannot. It needs
the workers running (`docker compose up -d`), and the auto-edit run for the ML
cut.

    manage.py smoke                 # proxy, archive, ML cut, cut render
    manage.py smoke --skip-ml       # without the model (no run, no card)
    manage.py smoke --keep          # leave the game and its files to look at
    manage.py smoke --seconds 120   # a longer rush

The game is made of a synthetic rush: it proves the plumbing, not the quality
of the proposals. The exit status is 1 when a job failed or timed out.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from core.models.cut import Cut
from core.models.game import Game
from core.models.job_log import JobLog
from core.models.render_queue.base import RenderQueueItemBase
from core.models.tournament import Tournament
from core.utils import rush_upload
from core.utils.rush_fingerprint import probe

if TYPE_CHECKING:
    from email.message import Message

    from django.core.management.base import CommandParser

#: The folder of the generated tournament, under the tournaments' folder.
TOURNAMENT_DIR = "smoke_test"
RUSH_NAME = "GX010001.MP4"
Status = RenderQueueItemBase.Status
#: The cut render lasts the 20 s of the two spans, plus the opening card.
CUT_DURATION = (18, 40)
PARTIAL_CONTENT = 206
BAD_GATEWAY = 502


class Command(BaseCommand):
    """Run each kind of job once and check what it produced."""

    help = __doc__

    def add_arguments(self, parser: CommandParser) -> None:
        """Declare the options."""
        parser.add_argument("--seconds", type=int, default=90, help="Rush length.")
        parser.add_argument(
            "--timeout", type=int, default=900, help="Seconds to wait per job."
        )
        parser.add_argument("--skip-ml", action="store_true", help="No ML cut.")
        parser.add_argument("--keep", action="store_true", help="Keep the game.")
        parser.add_argument(
            "--front-url",
            default="",
            help="Address of the web server as the backend reaches it (http://localhost): "
            "also check the front, the API and the videos through it.",
        )
        parser.add_argument(
            "--require-gpu",
            action="store_true",
            help="Fail unless an encode ran on the graphics card.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Seed the game, run the jobs, report, then clean up."""
        _ = args
        self.timeout: int = options["timeout"]
        self.results: list[tuple[str, bool, str]] = []
        self.hardware: set[str] = set()
        tournament = self.seed(options["seconds"])
        try:
            game = tournament.game_set.get()
            self.check_job("proxy", lambda: game.enqueue_proxy_render("low"), game)
            self.check_job("archive", lambda: game.enqueue_archive_render(), game)
            if not options["skip_ml"]:
                self.check_ml(game)
            self.check_cut_render(game)
            if options["front_url"]:
                self.check_proxy(options["front_url"].rstrip("/"))
            if options["require_gpu"] and "gpu" not in self.hardware:
                self.failed("graphics card", "no encode ran on it")
        finally:
            if not options["keep"]:
                self.clean_up(tournament)
        self.report()

    # --- the game -------------------------------------------------------

    def seed(self, seconds: int) -> Tournament:
        """Create the tournament, its game and the generated rush."""
        self.clean_up_previous()
        folder = Path(settings.TOURNAMENTS_BASE_DIR) / TOURNAMENT_DIR
        (folder / "rushs").mkdir(parents=True, exist_ok=True)
        rush = folder / "rushs" / RUSH_NAME
        self.stdout.write(f"Generating a {seconds} s rush: {rush}")
        _generate_rush(rush, seconds)
        tournament = Tournament.objects.create(
            name="Smoke test",
            short_name="smoke",
            date=timezone.localdate(),
            tournament_dir=TOURNAMENT_DIR,
            slug="smoke-test",
        )
        Game.objects.create(
            name="Smoke game",
            slug="smoke-game",
            tournament=tournament,
            files=[RUSH_NAME],
        )
        if rush_upload.adopt_from_disk(tournament, RUSH_NAME) is None:
            raise CommandError("The generated rush was not recorded.")
        return tournament

    def clean_up_previous(self) -> None:
        """Remove what an interrupted run left."""
        for tournament in Tournament.objects.filter(tournament_dir=TOURNAMENT_DIR):
            self.clean_up(tournament)

    def clean_up(self, tournament: Tournament) -> None:
        """Delete the generated tournament and its folder, nothing else."""
        folder = Path(settings.TOURNAMENTS_BASE_DIR) / TOURNAMENT_DIR
        tournament.delete()
        if folder.name == TOURNAMENT_DIR:
            shutil.rmtree(folder, ignore_errors=True)

    # --- the jobs -------------------------------------------------------

    def wait(self, item: RenderQueueItemBase) -> RenderQueueItemBase:
        """Wait for a job to end; return it, refreshed."""
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            item.refresh_from_db()
            if item.status in (Status.DONE, Status.FAILED):
                return item
            time.sleep(2)
        return item

    def passed(self, name: str, detail: str) -> None:
        """Note and print a check that passed."""
        self.results.append((name, True, detail))
        self.stdout.write(f"{self.style.SUCCESS('ok  ')} {name}: {detail}")

    def failed(self, name: str, detail: str) -> None:
        """Note and print a check that failed."""
        self.results.append((name, False, detail))
        self.stdout.write(f"{self.style.ERROR('FAIL')} {name}: {detail}")

    def hardware_of(self, item: RenderQueueItemBase) -> str:
        """Return what encoded a job, as its log says ("gpu h264_nvenc")."""
        log = JobLog.objects.filter(job_id=item.pk).first()
        if log is None or not log.encoder:
            return ""
        self.hardware.add(log.hardware)
        decode = "hw decode" if log.hw_decode else "cpu decode"
        return f"{log.hardware} {log.encoder}, {decode}"

    def check_job(self, name: str, enqueue: Any, game: Game) -> None:
        """Run a proxy or an archive and check the video it files."""
        started = time.monotonic()
        item = self.wait(enqueue())
        took = f"{time.monotonic() - started:.0f} s"
        if item.status != Status.DONE:
            self.failed(name, f"{item.status} after {took}: {item.error[:300]}")
            return
        game.refresh_from_db()
        video = game.archive_video if name == "archive" else game.video_proxy
        files = [f for f in video.files.all() if f.exists_on_disk] if video else []
        if not files:
            self.failed(name, "done, but no file on disk")
            return
        info = probe(Path(files[0].path))
        codec = info.get("video_codec") or info.get("codec") or ""
        used = self.hardware_of(item)
        self.passed(name, f"{took}, {files[0].quality} {codec} [{used}]")

    def check_ml(self, game: Game) -> None:
        """Propose a cut with the model, on the card."""
        cut = Cut.objects.create(
            name="Smoke ML", slug="smoke-ml", type_cut="ML", game=game
        )
        started = time.monotonic()
        item = self.wait(cut.enqueue_ml_generation())
        took = f"{time.monotonic() - started:.0f} s"
        if item.status != Status.DONE:
            self.failed("ml cut", f"{item.status}: {(item.error or '')[:400]}")
            return
        self.passed("ml cut", f"{took}, the model ran")

    def check_cut_render(self, game: Game) -> None:
        """Render a manual cut of two spans of the rush."""
        cut = Cut.objects.create(
            name="Smoke cut", slug="smoke-cut", type_cut="MAN", game=game
        )
        points = {
            "points": [{"in": 5.0, "out": 15.0}, {"in": 40.0, "out": 50.0}],
            "overlays": [],
        }
        cut.json_file.save("smoke_cut.json", ContentFile(json.dumps(points)))
        started = time.monotonic()
        item = self.wait(cut.enqueue_cut_render(preset="low"))
        took = f"{time.monotonic() - started:.0f} s"
        if item.status != Status.DONE:
            self.failed("cut render", f"{item.status}: {item.error[:300]}")
            return
        cut.refresh_from_db()
        video = cut.rendered_video
        files = [f for f in video.files.all() if f.exists_on_disk] if video else []
        if not files:
            self.failed("cut render", "done, but no file on disk")
            return
        duration = float(probe(Path(files[0].path)).get("duration") or 0)
        detail = (
            f"{took}, {duration:.1f} s (20 s of cut, plus the opening card) "
            f"[{self.hardware_of(item)}]"
        )
        if CUT_DURATION[0] < duration < CUT_DURATION[1]:
            self.passed("cut render", detail)
        else:
            self.failed("cut render", detail)

    def check_proxy(self, base: str) -> None:
        """Check the front, the API and a video through the web server."""
        self.check_url(
            "front",
            f"{base}/",
            lambda r: b"<app-root" in r.body,
            "the Angular page",
        )
        self.check_url(
            "front route",
            f"{base}/games",
            lambda r: b"<app-root" in r.body,
            "a route of the front gets the page, not a 404",
        )
        self.check_url(
            "api",
            f"{base}/api/",
            lambda r: b"<app-root" not in r.body and r.status != BAD_GATEWAY,
            "Django answers behind Caddy",
        )
        video = f"{base}/tournois/{TOURNAMENT_DIR}/rushs/{RUSH_NAME}"
        self.check_url(
            "video",
            video,
            lambda r: r.status == PARTIAL_CONTENT and "bytes 0-99/" in r.range,
            "a range of the rush, 206",
            headers={"Range": "bytes=0-99"},
        )
        self.check_url(
            "no listing",
            f"{base}/tournois/{TOURNAMENT_DIR}/rushs/",
            lambda r: RUSH_NAME.encode() not in r.body,
            "the folders of the videos are not listed",
        )
        self.check_url(
            "headers",
            f"{base}/",
            lambda r: r.headers.get("X-Content-Type-Options") == "nosniff",
            "Caddy sends its security headers",
        )

    def check_url(
        self,
        name: str,
        url: str,
        accept: Any,
        detail: str,
        headers: dict[str, str] | None = None,
    ) -> None:
        """GET `url` (waiting for the web server to come up) and judge the answer."""
        reply = None
        for _ in range(15):
            reply = _get(url, headers or {})
            if reply is not None:
                break
            time.sleep(2)
        if reply is None:
            self.failed(name, f"{url} does not answer")
        elif accept(reply):
            self.passed(name, f"{detail} ({reply.status})")
        else:
            self.failed(name, f"{url}: {reply.status}, {reply.body[:80]!r}")

    def report(self) -> None:
        """Print the summary and fail when a check did."""
        failed = [name for name, ok, _ in self.results if not ok]
        if failed:
            raise CommandError("Failed: " + ", ".join(failed))
        self.stdout.write(self.style.SUCCESS("Every job ran."))


class _Reply:
    """What a GET answered: status, start of the body, Content-Range."""

    def __init__(self, status: int, body: bytes, range_: str, headers: Message) -> None:
        self.status = status
        self.body = body
        self.range = range_
        self.headers = headers


def _get(url: str, headers: dict[str, str]) -> _Reply | None:
    """GET a URL; None when nothing answers, an error status is an answer."""
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return _Reply(
                response.status,
                response.read(65536),
                response.headers.get("Content-Range", ""),
                response.headers,
            )
    except urllib.error.HTTPError as exc:
        return _Reply(
            exc.code, exc.read(65536), exc.headers.get("Content-Range", ""), exc.headers
        )
    except OSError:
        return None


def _generate_rush(path: Path, seconds: int) -> None:
    """Write a 1080p HEVC rush with sound, as a GoPro's would be.

    The picture moves and the sound has some noise so that the encoders and
    the model have something to read.
    """
    command = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=size=1920x1080:rate=60000/1001:duration={seconds}",
        "-f",
        "lavfi",
        "-i",
        f"anoisesrc=d={seconds}:c=pink:r=48000:a=0.2",
        "-c:v",
        "libx265",
        "-preset",
        "ultrafast",
        "-crf",
        "28",
        "-c:a",
        "aac",
        str(path),
    ]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode:
        raise CommandError(f"ffmpeg could not generate the rush: {result.stderr}")

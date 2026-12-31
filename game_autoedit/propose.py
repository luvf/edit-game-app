"""Propose the cut of one game: ``python -m game_autoedit.propose``.

What the render queue runs, in a process of its own (`core.models.render_queue.
ml_cut`): the model leaves the memory and the graphics card with it.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from game_autoedit.config import Paths

if TYPE_CHECKING:
    from collections.abc import Sequence

    from game_autoedit.eval.decode import DecodeSpec


def add_decode_args(parser: argparse.ArgumentParser) -> None:
    """Add the decoding thresholds.

    None by default: what is not given comes from the run's tuning
    (`tune-decode`), or the decoder's own defaults for a run never tuned.
    """
    group = parser.add_argument_group("decoding (default: the run's setting)")
    group.add_argument("--threshold-in", type=float)
    group.add_argument("--threshold-out", type=float)
    group.add_argument("--min-peak-distance", type=float)
    group.add_argument(
        "--min-gap",
        type=float,
        help="minimal dead time between two points; below it, the two "
        "segments are merged (0 to turn off)",
    )
    group.add_argument("--min-duration", type=float)
    group.add_argument("--max-duration", type=float)
    group.add_argument("--inside-veto", type=float)
    group.add_argument(
        "--snap",
        dest="snap",
        action="store_true",
        default=True,
        help="snap the boundaries between two drum beats (default)",
    )
    group.add_argument(
        "--no-snap", dest="snap", action="store_false", help="do not snap"
    )
    group.add_argument(
        "--snap-fraction",
        type=float,
        help="position between two beats: 0 on the beat, 0.5 in the middle",
    )
    group.add_argument(
        "--inside-weight",
        type=float,
        help="share of a boundary's score coming from the step of `inside`",
    )
    group.add_argument(
        "--inside-smoothing",
        type=float,
        help="width of the smoothing of `inside`, in seconds",
    )


def add_propose_args(parser: argparse.ArgumentParser) -> None:
    """Add what a proposal needs: the game, the run, where to write."""
    add_decode_args(parser)
    parser.add_argument(
        "--record",
        required=True,
        metavar="FILE",
        help="the game, its sources and its cut, as the application wrote "
        "them (core.autoedit)",
    )
    parser.add_argument("--run", required=True, help="name of the run to use")
    parser.add_argument(
        "--out", required=True, help="folder to write the cut and the curves to"
    )
    parser.add_argument("--device")


def decode_spec_from_args(
    args: argparse.Namespace, base: DecodeSpec | None = None
) -> DecodeSpec:
    """Return `base` with the thresholds given on the command line.

    Args:
        args: the parsed flags; a threshold left out is None.
        base: the run's tuned decoding; the decoder's defaults when None.
    """
    from game_autoedit.eval.decode import DecodeSpec

    spec = base or DecodeSpec()
    given = {
        name: getattr(args, name)
        for name in (
            "snap_fraction",
            "min_peak_distance",
            "min_gap",
            "min_duration",
            "max_duration",
            "inside_veto",
            "inside_weight",
            "inside_smoothing",
        )
        if getattr(args, name, None) is not None
    }
    threshold = dict(spec.threshold)
    if getattr(args, "threshold_in", None) is not None:
        threshold["in"] = args.threshold_in
    if getattr(args, "threshold_out", None) is not None:
        threshold["out"] = args.threshold_out
    return replace(spec, threshold=threshold, **given)


def run_decode(paths: Paths, run: str) -> DecodeSpec:
    """Return the decoding tuned for a run, or the defaults."""
    from game_autoedit.runs import load_decode_spec

    spec: DecodeSpec = load_decode_spec(paths.runs / run)
    return spec


def propose(args: argparse.Namespace, paths: Paths) -> int:
    """Propose a cut for one game, for the application to attach.

    Unlike `predict`, this needs no labels, no manifest and no prebuilt cache:
    it is what the render queue calls, on a game that may have been filmed
    yesterday. The game comes as the record the application wrote for it.
    """
    from game_autoedit.data.catalog import UnusableGameError
    from game_autoedit.data.manifest import load_game
    from game_autoedit.service import ProposalOptions, generate_cut

    try:
        proposal = generate_cut(
            load_game(Path(args.record)),
            run=args.run,
            out_dir=Path(args.out),
            paths=paths,
            options=ProposalOptions(
                decode_spec=decode_spec_from_args(args, run_decode(paths, args.run)),
                device=args.device,
                snap=args.snap,
            ),
        )
    except UnusableGameError as error:
        print(f"Proposal failed: {error}")
        return 1

    print(proposal.summary())
    print(f"{proposal.cut_path}\n{proposal.curves_path}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line."""
    parser = argparse.ArgumentParser(
        prog="python -m game_autoedit.propose", description="Propose a cut for a game."
    )
    add_propose_args(parser)
    return propose(parser.parse_args(argv), Paths())


if __name__ == "__main__":
    sys.exit(main())

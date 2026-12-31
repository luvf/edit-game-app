import { Msg } from '../../core/i18n/i18n.service';
import { computed, Injectable, signal } from '@angular/core';
import { Cut } from '../../core/models/models';
import { FALLBACK_FPS } from '../video-player/video-player';
import { scoringEvents, StartScore, stateAtFrame } from '../scoreboard';

/** A section of the cut, in rush frames. */
export type CutPoint = {
  in: number;
  out: number;
  point?: 'left' | 'right' | 'nopoint';
};

/**
 * An event of the cut, in rush frames.
 *
 * It has only an instant, no duration: a side switch or a set end falls
 * between two points, a warning shows from its `tc`.
 */
export type CutEvent = {
  type: 'SideSwitch' | 'SetEnd' | 'Warning' | 'FalseStart';
  tc: number;
  /** What the event says, translated where it is shown. */
  label: Msg;
};

/**
 * A review marker laid on the timeline, in rush frames.
 *
 * `review` is what the model proposed without being sure, `rejected` what it
 * nearly proposed. Both say the same thing to the editor: this is where to
 * go and look.
 */
export type ReviewMarker = {
  frame: number;
  kind: string;
  detail: string;
  source: 'review' | 'rejected';
};

@Injectable()
export class GameEditCutsStateService {
  readonly rushFrame = signal(0);
  readonly renderedFrame = signal(0);
  readonly activeCut = signal<Cut | null>(null);
  /**
   * Frame rate of the rush, fed by the player. The cut points are expressed
   * in frames of this rush: this fps must convert them to seconds, not a
   * constant.
   */
  readonly rushFps = signal(FALLBACK_FPS);
  /** Duration of the rush in frames, only known once the source is loaded. */
  readonly rushDurationFrames = signal(0);
  /**
   * Points of the open cut, published again by `CutDetailComponent` at each
   * edit. It is what the timeline highlights under the player: it lives next
   * to the player, not in the tab, so it cannot read them directly.
   */
  readonly activeCutPoints = signal<CutPoint[]>([]);
  /**
   * Events of the open cut, published with the points. The timeline lays
   * them on the bar: it is the only view where a side switch is seen falling
   * between two given points.
   */
  readonly activeCutEvents = signal<CutEvent[]>([]);
  /**
   * The score when the recording of the game starts, if it was already under
   * way. It is the game's info, shared by all its cuts.
   */
  readonly startScore = signal<StartScore | undefined>(undefined);
  /** Rank of the point under the playhead, `null` between two points. */
  readonly activePointIndex = computed(() => {
    const frame = this.rushFrame();
    const index = this.activeCutPoints().findIndex(
      (point) => point.in <= frame && frame <= point.out,
    );
    return index < 0 ? null : index;
  });

  /**
   * Score the render will show at the player's instant, already in the
   * video's direction: « left – right ».
   *
   * Between two points, it is the next point's: the edit skips this gap, and
   * what one wants to check by standing there is the score the rest will
   * restart with. Empty while no point is known.
   */
  readonly activeCutScore = computed(() => {
    const points = this.activeCutPoints();
    if (!points.length) return '';

    const state = stateAtFrame(
      points,
      scoringEvents(this.activeCutEvents()),
      this.rushFrame(),
      this.startScore(),
    );
    return `${state.leftScore} – ${state.rightScore}`;
  });
  /**
   * Index of the hovered point, shared between the list and the timeline so
   * that hovering one highlights the other. `null` when nothing is hovered.
   */
  readonly hoveredPointIndex = signal<number | null>(null);
  /**
   * What another threshold setting would give, without writing anything.
   *
   * Re-decoding is free but would overwrite the corrections already made by
   * hand: it therefore shows under the current edit until someone says
   * « apply ».
   */
  readonly previewPoints = signal<CutPoint[]>([]);
  /** The places to check of the open cut, empty for a manual cut. */
  readonly reviewMarkers = signal<ReviewMarker[]>([]);
}

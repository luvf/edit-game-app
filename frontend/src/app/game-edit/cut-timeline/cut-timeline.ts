import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  model,
  OnDestroy,
  output,
  signal,
} from '@angular/core';
import { CutCurves } from '../../core/models/models';
import {
  CutEvent,
  CutPoint,
  ReviewMarker,
} from '../game-edit-cuts/game-edit-cuts-state';
import { scorers, scoringEvents, Side } from '../scoreboard';
import { TranslocoPipe } from '@jsverse/transloco';
import { I18nService } from '../../core/i18n/i18n.service';

/** A point projected on the bar, as a percentage of the rush's duration. */
type Segment = {
  /** Rank in the list of points, kept: filtering shifts the indices. */
  index: number;
  left: number;
  width: number;
  /**
   * The team that scores, `nopoint` when nobody scores.
   *
   * The bar is coloured by team and not by side of the field: the teams
   * change sides during the game, so a `left` point before the switch and a
   * `left` point after it are not of the same side.
   */
  scorer: Side | 'nopoint';
  title: string;
};

/** An event laid on the bar, as a percentage of the rush's duration. */
type Marker = {
  left: number;
  type: CutEvent['type'];
  title: string;
};

/** A place to check, laid on the bar. */
type ReviewTick = {
  left: number;
  frame: number;
  source: ReviewMarker['source'];
  title: string;
};

/** A curve ready to draw, plus the threshold a peak had to cross. */
type Curve = {
  channel: 'in' | 'out' | 'inside';
  points: string;
  threshold: number | null;
};

/** Height of the curves' frame. The x axis stays the bar's. */
const CURVE_HEIGHT = 100;

/** What a band's tooltip and the legend under the bar say. */
const SCORER_LABEL: Record<Side | 'nopoint', string> = {
  team1: 'timeline.team1',
  team2: 'timeline.team2',
  nopoint: 'cuts.noPoint',
};

@Component({
  selector: 'app-cut-timeline',
  standalone: true,
  imports: [TranslocoPipe],
  templateUrl: './cut-timeline.html',
  styleUrl: './cut-timeline.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class CutTimelineComponent implements OnDestroy {
  readonly durationFrames = input(0);
  readonly currentFrame = input(0);
  readonly points = input<CutPoint[]>([]);
  readonly events = input<CutEvent[]>([]);
  private readonly i18n = inject(I18nService);
  readonly fps = input(60);
  /**
   * The model's curves, when the cut carries them. Without them, the band is
   * not rendered at all: a cut edited by hand will never have any.
   */
  readonly curves = input<CutCurves | null>(null);
  /**
   * What another threshold setting would propose. Drawn under the current
   * edit, to compare before overwriting anything.
   */
  readonly previewPoints = input<CutPoint[]>([]);
  /** The places the model flags, laid on the bar and clickable. */
  readonly reviewMarkers = input<ReviewMarker[]>([]);

  readonly seek = output<number>();
  /** Point hovered, here or in the list of points. */
  readonly hoveredIndex = model<number | null>(null);

  /** Frame hovered, for the tooltip. `null` when the cursor left. */
  readonly hoverFrame = signal<number | null>(null);

  readonly segments = computed<Segment[]>(() => this.project(this.points()));

  /** Projects a list of points as bars, as a percentage of the duration. */
  private project(points: CutPoint[]): Segment[] {
    const duration = this.durationFrames();
    if (duration <= 0) return [];

    const scoring = scorers(points, scoringEvents(this.events()));

    return points
      .map((point, index) => {
        const start = Math.max(0, Math.min(duration, point.in));
        const end = Math.max(start, Math.min(duration, point.out));
        const scorer: Side | 'nopoint' = scoring[index] ?? 'nopoint';
        return {
          index,
          left: (start / duration) * 100,
          width: Math.max(((end - start) / duration) * 100, 0.25),
          scorer,
          title: `${this.timecode(start)} → ${this.timecode(end)} — ${this.i18n.t(SCORER_LABEL[scorer])}`,
        };
      })
      .filter((segment) => segment.left < 100);
  }

  /** The review markers, in their own lane under the bar. */
  readonly reviewTicks = computed<ReviewTick[]>(() => {
    const duration = this.durationFrames();
    if (duration <= 0) return [];

    return this.reviewMarkers()
      .filter((marker) => marker.frame >= 0 && marker.frame <= duration)
      .map((marker) => ({
        left: (marker.frame / duration) * 100,
        frame: marker.frame,
        source: marker.source,
        title: `${this.timecode(marker.frame)} — ${marker.detail}`,
      }));
  });

  /**
   * Jumps to the flagged place.
   *
   * `stopPropagation` because the whole bar is a scrub: without it, the
   * click would also be read as a move to the pointer's position, that is a
   * few frames off instead of the exact frame.
   */
  onReviewTick(tick: ReviewTick, event: Event): void {
    event.stopPropagation();
    this.seek.emit(tick.frame);
  }

  /** The preview of another setting, on the same axis as the current edit. */
  readonly previewSegments = computed<Segment[]>(() =>
    this.project(this.previewPoints()),
  );

  /**
   * The cut's events, laid at their timecode.
   *
   * A side switch shows nowhere else: in the list its timecode is read, here
   * one sees between which points it falls.
   */
  readonly markers = computed<Marker[]>(() => {
    const duration = this.durationFrames();
    if (duration <= 0) return [];

    return this.events()
      .filter((event) => event.tc >= 0 && event.tc <= duration)
      .map((event) => ({
        left: (event.tc / duration) * 100,
        type: event.type,
        title: `${this.timecode(event.tc)} — ${this.i18n.msg(event.label)}`,
      }));
  });

  readonly playheadPercent = computed(() => {
    const duration = this.durationFrames();
    if (duration <= 0) return 0;
    return Math.max(0, Math.min(100, (this.currentFrame() / duration) * 100));
  });

  readonly hoverPercent = computed(() => {
    const duration = this.durationFrames();
    const frame = this.hoverFrame();
    if (duration <= 0 || frame === null) return 0;
    return Math.max(0, Math.min(100, (frame / duration) * 100));
  });

  readonly hoverTimecode = computed(() => {
    const frame = this.hoverFrame();
    return frame === null ? '' : this.timecode(frame);
  });

  /**
   * How far the curves reach on the bar, as a percentage.
   *
   * The curves are in archive seconds, the bar in rush frames. The
   * conversion happens here rather than stretching the curves over the whole
   * width: if the two durations diverge, it must show.
   */
  readonly curveSpan = computed(() => {
    const curves = this.curves();
    const duration = this.durationFrames();
    if (!curves || duration <= 0) return 0;
    const fps = curves.fps || this.fps();
    return (curves.duration * fps * 100) / duration;
  });

  /** The three curves, in the band frame's coordinates. */
  readonly curveShapes = computed<Curve[]>(() => {
    const curves = this.curves();
    const span = this.curveSpan();
    if (!curves || span <= 0) return [];

    const thresholds = curves.decode?.threshold ?? {};
    return (['inside', 'out', 'in'] as const)
      .filter((channel) => curves[channel]?.length)
      .map((channel) => ({
        channel,
        points: this.polyline(curves[channel], span),
        threshold: channel === 'inside' ? null : (thresholds[channel] ?? null),
      }));
  });

  /** The height of a threshold in the frame, for the dotted line. */
  thresholdY(threshold: number): number {
    return (1 - threshold) * CURVE_HEIGHT;
  }

  /**
   * The three probabilities under the cursor, for the tooltip.
   *
   * It is what makes the band readable: one sees a peak rise, and wants to
   * know by how much it missed the threshold.
   */
  readonly hoverValues = computed<string>(() => {
    const curves = this.curves();
    const frame = this.hoverFrame();
    const duration = this.durationFrames();
    if (!curves || frame === null || duration <= 0) return '';

    const span = this.curveSpan();
    const length = curves.in?.length ?? 0;
    if (!length || span <= 0) return '';
    const ratio = (frame / duration) * (100 / span);
    if (ratio < 0 || ratio > 1) return '';

    const index = Math.min(length - 1, Math.round(ratio * (length - 1)));
    const read = (values: number[] | undefined) =>
      (values?.[index] ?? 0).toFixed(2);
    return this.i18n.t('timeline.curveValues', {
      in: read(curves.in),
      out: read(curves.out),
      inside: read(curves.inside),
    });
  });

  private scrubbing = false;
  private pendingSeekFrame: number | null = null;
  private rafId: number | null = null;

  ngOnDestroy(): void {
    if (this.rafId !== null) cancelAnimationFrame(this.rafId);
  }

  onPointerDown(event: PointerEvent): void {
    if (this.durationFrames() <= 0) return;
    const track = event.currentTarget as HTMLElement;
    track.setPointerCapture(event.pointerId);
    this.scrubbing = true;
    this.queueSeek(this.frameAt(event, track));
  }

  onPointerMove(event: PointerEvent): void {
    if (this.durationFrames() <= 0) return;
    const track = event.currentTarget as HTMLElement;
    const frame = this.frameAt(event, track);
    this.hoverFrame.set(frame);
    if (this.scrubbing) this.queueSeek(frame);
  }

  onPointerUp(event: PointerEvent): void {
    this.scrubbing = false;
    const track = event.currentTarget as HTMLElement;
    if (track.hasPointerCapture(event.pointerId)) {
      track.releasePointerCapture(event.pointerId);
    }
  }

  onPointerLeave(): void {
    this.hoverFrame.set(null);
    this.hoveredIndex.set(null);
  }

  onSegmentEnter(index: number): void {
    this.hoveredIndex.set(index);
  }

  onSegmentLeave(): void {
    this.hoveredIndex.set(null);
  }

  /**
   * Projects a curve into a polyline's `points` attribute.
   *
   * The frame is 100 wide like the bar, so an x is already a percentage, and
   * y goes down when the probability goes up.
   */
  private polyline(values: number[], span: number): string {
    const last = Math.max(values.length - 1, 1);
    return values
      .map((value, index) => {
        const x = ((index / last) * span).toFixed(3);
        const y = ((1 - value) * CURVE_HEIGHT).toFixed(2);
        return `${x},${y}`;
      })
      .join(' ');
  }

  timecode(frameValue: number): string {
    const nominalFps = Math.max(1, Math.round(this.fps()));
    const totalSeconds = Math.floor(Math.max(0, frameValue) / nominalFps);
    const hours = Math.floor(totalSeconds / 3600);
    const minutes = Math.floor(totalSeconds / 60) % 60;
    const seconds = totalSeconds % 60;
    const head = hours > 0 ? `${hours}:` : '';
    return `${head}${minutes.toString().padStart(2, '0')}:${seconds
      .toString()
      .padStart(2, '0')}`;
  }

  private frameAt(event: PointerEvent, track: HTMLElement): number {
    const rect = track.getBoundingClientRect();
    if (rect.width <= 0) return 0;
    const ratio = Math.min(
      1,
      Math.max(0, (event.clientX - rect.left) / rect.width),
    );
    return Math.round(ratio * this.durationFrames());
  }

  /**
   * A scrub fires at each `pointermove`. With a GOP of several seconds, each
   * seek costs a decoding: only one per display frame is kept.
   */
  private queueSeek(frame: number): void {
    this.pendingSeekFrame = frame;
    if (this.rafId !== null) return;

    this.rafId = requestAnimationFrame(() => {
      this.rafId = null;
      const target = this.pendingSeekFrame;
      this.pendingSeekFrame = null;
      if (target !== null) this.seek.emit(target);
    });
  }
}

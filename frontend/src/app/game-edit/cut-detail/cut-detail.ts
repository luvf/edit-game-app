import { CanDirective } from '../../core/auth/can.directive';
import {
  UploadOptionsComponent,
  UploadPrivacy,
  uploadRefusal,
  uploadRefusalKey,
} from '../../youtube-upload/upload-options';
import {
  afterRenderEffect,
  ChangeDetectionStrategy,
  Component,
  computed,
  DestroyRef,
  effect,
  ElementRef,
  EventEmitter,
  HostListener,
  inject,
  Input,
  input,
  OnChanges,
  Output,
  signal,
  SimpleChanges,
  untracked,
} from '@angular/core';
import { CommonModule } from '@angular/common';
import { HttpClient } from '@angular/common/http';
import {
  Cut,
  CutComment,
  CutReviewItem,
  CutSideGuess,
  DecodeSettings,
} from '../../core/models/models';
import { ButtonModule } from 'primeng/button';
import { CutsService } from '../../core/services/misc-hateoas-models.service';
import { FormsModule } from '@angular/forms';
import {
  CutEvent,
  CutPoint,
  GameEditCutsStateService,
  ReviewMarker,
} from '../game-edit-cuts/game-edit-cuts-state';
import { cutRenderPresets } from '../../core/services/preset-service';
import { YoutubeVideosService } from '../../core/services/youtube-videos.service';
import { buildStates, stateAt } from '../scoreboard';
import { SelectModule } from 'primeng/select';
import { EditHistory } from './edit-history';
import { TranslocoPipe } from '@jsverse/transloco';
import { I18nService, rawMsg } from '../../core/i18n/i18n.service';
import { AppNumberPipe } from '../../core/i18n/locale.pipes';

type Point = CutPoint;

/**
 * The three positions of the point selector, in display order. `short` is
 * what fits in the row, `label` what the tooltip and the screen reader say.
 */
const POINT_OPTIONS: {
  value: NonNullable<Point['point']>;
  short: string;
  label: string;
}[] = [
  { value: 'left', short: 'L', label: 'cutDetail.point.left' },
  { value: 'nopoint', short: '–', label: 'cutDetail.point.nopoint' },
  { value: 'right', short: 'R', label: 'cutDetail.point.right' },
];

/**
 * The decoder's default thresholds, for a proposal made before its comment
 * recorded them. Otherwise, the sliders start from the comment's: those
 * `tune-decode` set for its run.
 */
const FALLBACK_DECODE: DecodeSettings = {
  threshold_in: 0.5,
  threshold_out: 0.7,
  min_gap: 30,
  snap: true,
};

/** The thresholds a proposal was decoded with. */
function proposedDecode(comment: CutComment | undefined): DecodeSettings {
  const decode = comment?.decode;
  return {
    threshold_in: decode?.threshold?.in ?? FALLBACK_DECODE.threshold_in,
    threshold_out: decode?.threshold?.out ?? FALLBACK_DECODE.threshold_out,
    min_gap: decode?.min_gap ?? FALLBACK_DECODE.min_gap,
    snap: comment?.model?.snapped ?? FALLBACK_DECODE.snap,
  };
}

/**
 * Ce qu'on ecrit le plus souvent dans un warning, propose sous chaque champ.
 * Les champs restent libres : n'importe quel autre texte passe.
 */
const WARNING_TYPES = ['Replay', 'Warning', 'Information'];
const WARNING_TEXTS = [
  'Ignored hit',
  'Confusing situation',
  'Unclear situation',
];

/**
 * The time without change after which the cut saves itself: enough not to
 * write at each digit of a typed timecode.
 */
const AUTOSAVE_DELAY_MS = 1500;

/** Where the cut's saving stands, for the bar's indicator. */
type SaveStatus = 'saved' | 'pending' | 'saving' | 'error';

const SAVE_LABELS: Record<SaveStatus, string> = {
  saved: 'cutDetail.save.saved',
  pending: 'cutDetail.save.pending',
  saving: 'cutDetail.save.saving',
  error: 'cutDetail.save.error',
};

/**
 * True when the key goes to a field one types into: Ctrl+Z undoes the
 * typing there, as everywhere else. A checkbox or a point selector is not
 * one.
 */
function isTextField(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  if (target.isContentEditable || target instanceof HTMLTextAreaElement) {
    return true;
  }
  return (
    target instanceof HTMLInputElement &&
    !['checkbox', 'radio', 'range', 'button', 'submit'].includes(target.type)
  );
}

/** Compteur de groupes de radios, voir `switchName`. */
let nextSwitchGroupId = 0;

/**
 * An event that changes how the score reads without drawing anything: the
 * teams change sides, or a set ends.
 */
type ScoreEventOverlay = {
  type: 'SideSwitch' | 'SetEnd';
  tc: number;
};

type WarningOverlay = {
  type: 'Warning';
  warning_type: string;
  text: string;
  tc: number;
  length?: number;
};

/**
 * A false start: the teams left before the signal. It is neither a point
 * nor a warning: the render keeps one second of it from `tc` and names it
 * « False start » for two and a half seconds, followed by `text` when there
 * is one. It does not count in the score.
 */
type FalseStartOverlay = {
  type: 'FalseStart';
  tc: number;
  text: string;
};

/**
 * What a cut's overlay list carries. What the game is (teams, condition,
 * sets, starting score) lives on the game, not in the file.
 */
type Overlay = ScoreEventOverlay | WarningOverlay | FalseStartOverlay;

/** Everything that lives in the list: each overlay has a timecode. */
type TimedOverlay = Overlay;

/**
 * A row of the single list: a point of the edit, or an event.
 *
 * Both are put together and sorted by timecode, because a side switch only
 * makes sense between two given points: in a separate column one never sees
 * where it falls.
 */
type Row =
  | { kind: 'point'; point: Point; index: number }
  | { kind: 'event'; overlay: TimedOverlay };

/** The timecode that places a row in the list. */
function rowFrame(row: Row): number {
  return row.kind === 'point' ? row.point.in : row.overlay.tc;
}

/** The timecode of an overlay. */
function overlayFrame(overlay: Overlay): number {
  return overlay.tc;
}

/** What the timeline lays on the bar: everything that has a timecode. */
function timelineEvents(overlays: readonly Overlay[]): CutEvent[] {
  return overlays.map((overlay) => ({
    type: overlay.type,
    tc: overlay.tc,
    label:
      overlay.type === 'Warning'
        ? overlay.warning_type || overlay.text
          ? rawMsg(overlay.warning_type || overlay.text)
          : { key: 'events.warning' }
        : overlay.type === 'FalseStart'
          ? overlay.text
            ? { key: 'events.falseStartWith', params: { text: overlay.text } }
            : { key: 'events.falseStart' }
          : overlay.type === 'SideSwitch'
            ? { key: 'events.sideSwitch' }
            : { key: 'events.setEnd' },
  }));
}

/** A checkbox under the list of points, and the key it writes in `display`. */
type RenderOption = {
  key: 'intro' | 'tail' | 'stabilise';
  label: string;
  hint: string;
  fallback: boolean;
};

/** The render options, with the defaults the render applies itself. */
const RENDER_OPTIONS: RenderOption[] = [
  {
    key: 'intro',
    label: 'cutDetail.option.intro',
    hint: 'cutDetail.option.introHint',
    fallback: true,
  },
  {
    key: 'tail',
    label: 'cutDetail.option.tail',
    hint: 'cutDetail.option.tailHint',
    fallback: true,
  },
  {
    key: 'stabilise',
    label: 'cutDetail.option.stabilise',
    hint: 'cutDetail.option.stabiliseHint',
    fallback: false,
  },
];

type CutPayload = {
  points: Point[];
  overlays: Overlay[];
  /**
   * The block left by the model. Kept as it is, including through a manual
   * save: it is the cut's provenance and the list of places to check, and
   * overwriting it when saving a timecode would be a silent loss.
   */
  comment?: CutComment;
  /**
   * Les choix de montage : tableau de score, carte d'ouverture,
   * stabilisation. Conserve tel quel pour la meme raison que `comment` — un
   * enregistrement qui ne connait pas une option ne doit pas l'effacer.
   */
  display?: Record<string, unknown>;
  /**
   * Checked when someone reviewed the whole cut: points, sides, false starts
   * and side switches. Training then takes the absence of an event as a real
   * absence, not as an oversight.
   */
  reviewed?: boolean;
};

/**
 * True when the cut's last point (the latest in the game) has a scoring
 * side: sides are filled in order, so the cut is then reviewed.
 */
export function lastPointScored(points: Point[]): boolean {
  if (!points.length) return false;
  const last = points.reduce((latest, point) =>
    point.in >= latest.in ? point : latest,
  );
  return last.point === 'left' || last.point === 'right';
}

/**
 * The suggestion that covers this point most, if there is one.
 *
 * By overlap and not by equal timecodes: the suggestions were computed on
 * the proposed segments, and moving a boundary must not make the model's
 * opinion disappear on the point being tuned. A point no suggestion covers
 * has none.
 */
export function suggestionForPoint(
  sides: CutSideGuess[] | undefined,
  point: Point,
): CutSideGuess | null {
  let best: CutSideGuess | null = null;
  let bestOverlap = 0;
  for (const side of sides ?? []) {
    const overlap = Math.min(point.out, side.out) - Math.max(point.in, side.in);
    if (overlap > bestOverlap) {
      best = side;
      bestOverlap = overlap;
    }
  }
  return best;
}

/** A row of the « to check » list, ready to show. */
type ReviewRow = ReviewMarker & { timecode: string };

/**
 * The review reasons the model writes; each one is `review.<kind>` in the
 * translation files.
 */
const REVIEW_KINDS = new Set([
  'in_incertain',
  'out_incertain',
  'segment_long',
  'pause_longue',
  'in_isole',
  'out_orphelin',
  'in_non_referme',
  'segment_court',
  'segment_trop_long',
  'inside_faible',
  'fusion',
]);

@Component({
  selector: 'app-cut-detail',
  standalone: true,

  imports: [
    CanDirective,
    UploadOptionsComponent,
    CommonModule,
    ButtonModule,
    FormsModule,
    SelectModule,
    TranslocoPipe,
    AppNumberPipe,
  ],
  templateUrl: './cut-detail.html',
  styleUrl: './cut-detail.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class CutDetailComponent implements OnChanges {
  @Input() cut: Cut | null = null;
  /**
   * Narrow layout: the info panel goes above the list in a single column.
   * The choice comes from the parent, which measures the panel.
   */
  readonly compact = input(false);
  @Output() seekToFrame = new EventEmitter<number>();
  protected readonly warningTypes = WARNING_TYPES;
  protected readonly warningTexts = WARNING_TEXTS;

  payload = signal<CutPayload | null>(null);
  /**
   * The list shown: points and events put together.
   *
   * It is only rebuilt on load, on add, on delete and on « Fix ». Sorting at
   * each keystroke would make the row under the cursor jump while a
   * timecode is being typed.
   */
  readonly rows = signal<Row[]>([]);
  readonly parseError = signal<string | null>(null);
  valid = signal(true);
  queuePreset = 'high_av1';
  /** A YouTube master, rendered next to the high render. */
  withMaster = true;
  readonly uploadChannel = signal<number | null>(null);
  readonly uploadPrivacy = signal<UploadPrivacy>('unlisted');
  /** What the last render asked said, when it needs saying. */
  readonly queueMessage = signal('');
  protected readonly renderPresets = cutRenderPresets;
  /** The channels the theme is chosen among. */
  protected readonly themeChoices = signal<{ pk: number; name: string }[]>([]);
  private readonly defaultTheme = signal<number | null>(null);
  private readonly i18n = inject(I18nService);
  private readonly channelsService = inject(YoutubeVideosService);
  protected readonly pointOptions = POINT_OPTIONS;
  /**
   * Prefix of the point selector's `name`s. Radios of the same `name` form a
   * single group for the browser, and `preserveContent` keeps several cuts
   * alive: without a prefix unique per component, changing a row's point
   * would unselect the same row of another cut.
   */
  protected readonly switchName = `cut-point-${++nextSwitchGroupId}-`;
  /**
   * The places to check, in time order.
   *
   * What the model proposed without being sure and what it nearly proposed
   * are mixed: for the editor it is the same instruction — go and look there
   * — and separating them would make them read two lists.
   */
  readonly reviewRows = computed<ReviewRow[]>(() => {
    const comment = this.payload()?.comment;
    if (!comment) return [];

    const fps = comment.fps || this.state.rushFps();
    const rows = [
      ...this.toMarkers(comment.review, 'review', fps),
      ...this.toMarkers(comment.rejected, 'rejected', fps),
    ].sort((a, b) => a.frame - b.frame);
    return rows.map((marker) => ({
      ...marker,
      timecode: this.formatTimecode(marker.frame),
    }));
  });

  /** The translated label of a reason, or the raw reason if it is unknown. */
  reviewLabel(kind: string): string {
    return REVIEW_KINDS.has(kind) ? this.i18n.t(`review.${kind}`) : kind;
  }

  /** Envoie le lecteur a l'endroit signale. */
  onReviewSeek(row: ReviewRow): void {
    this.seekToFrame.emit(row.frame);
  }

  private toMarkers(
    items: CutReviewItem[] | undefined,
    source: ReviewMarker['source'],
    fps: number,
  ): ReviewMarker[] {
    return (items ?? [])
      .filter((item) => Number.isFinite(item?.at))
      .map((item) => ({
        frame: Math.max(0, Math.round(item.at * fps)),
        kind: String(item.kind ?? ''),
        detail: String(item.detail ?? ''),
        source,
      }));
  }

  /** Decoding settings, when the cut carries curves. */
  readonly decode = signal<DecodeSettings>({ ...FALLBACK_DECODE });
  /** Summary of the last preview, or `null` while nothing was turned. */
  readonly decodePreview = signal<{
    segments: number;
    kept: number;
    snapped: boolean;
  } | null>(null);
  readonly decodePending = signal(false);
  private decodeTimer: ReturnType<typeof setTimeout> | null = null;
  /** What can be undone and redone, since the cut was opened. */
  readonly history = new EditHistory();
  /**
   * Changes save themselves, `AUTOSAVE_DELAY_MS` after the last one;
   * « Save » saves right away.
   */
  readonly saveStatus = signal<SaveStatus>('saved');
  readonly saveLabel = computed(() =>
    this.i18n.t(SAVE_LABELS[this.saveStatus()]),
  );
  private saveTimer: ReturnType<typeof setTimeout> | null = null;
  /** The "reviewed" box was changed by hand: we stop ticking it ourselves. */
  private reviewedByHand = false;
  /** A save in progress; the next one waits for it to finish. */
  private saving = false;
  private saveAgain = false;
  private http = inject(HttpClient);
  private cutService = inject(CutsService);
  private state = inject(GameEditCutsStateService);
  /** Point hovered, shared with the timeline under the player. */
  readonly hoveredPoint = this.state.hoveredPointIndex;

  /**
   * The point to highlight in the list: the one under the playhead, or else
   * the nearest to it, to see where one is without looking for it. `null`
   * when this cut is not the player's, or when it has no point.
   */
  readonly currentPointIndex = computed(() => {
    if (this.state.activeCut()?.pk !== this.cut?.pk) return null;
    const frame = this.state.rushFrame();
    let closest: number | null = null;
    let closestDistance = Number.POSITIVE_INFINITY;
    for (const [index, point] of (this.payload()?.points ?? []).entries()) {
      const start = Number(point.in);
      const end = Number(point.out);
      if (!Number.isFinite(start) || !Number.isFinite(end)) continue;
      const distance =
        frame < start ? start - frame : frame > end ? frame - end : 0;
      if (distance < closestDistance) {
        closestDistance = distance;
        closest = index;
      }
    }
    return closest;
  });

  /** True when the point is already given a side: it is done. */
  isScored(point: Point): boolean {
    return point.point === 'left' || point.point === 'right';
  }

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  /** The frame of a jump asked from the list, until the player is there. */
  private listSeekFrame: number | null = null;

  constructor() {
    this.channelsService.channels().subscribe({
      next: (channels) => {
        this.themeChoices.set(
          channels.map((c) => ({ pk: c.pk, name: c.name })),
        );
        // A cut that names none takes the channel a video goes to by default.
        this.defaultTheme.set(
          (channels.find((c) => c.is_default) ?? channels[0])?.pk ?? null,
        );
      },
      error: (e) => console.error('Loading the channels failed', e),
    });

    // Closing the tab or leaving the game does not wait for the end of the delay.
    inject(DestroyRef).onDestroy(() => {
      if (this.saveTimer) this.saveNow();
    });

    // The timeline lives next to the player: only the open cut sends it its
    // sections, otherwise the tabs kept alive by `preserveContent` would
    // overwrite one another.
    effect(() => {
      // Both signals are read before any `return`: an effect only
      // subscribes again to what it read on its last run, and leaving earlier
      // would make it deaf to changes of `payload`.
      const payload = this.payload();
      const points = payload?.points ?? [];
      const overlays = payload?.overlays ?? [];
      const isActive = this.state.activeCut()?.pk === this.cut?.pk;
      if (!isActive) return;
      this.state.activeCutPoints.set([...points]);
      this.state.activeCutEvents.set(timelineEvents(overlays));
      this.state.reviewMarkers.set(this.reviewRows());
    });

    // The current point stays in the middle of the list during playback; at
    // the ends, the scrolling stops by itself.
    afterRenderEffect(() => {
      const index = this.currentPointIndex();
      // A jump asked from the list aims at a row in view: the list does not
      // move. Only playback, the timeline and the player recentre it.
      const fromList = this.listSeekFrame;
      this.listSeekFrame = null;
      if (fromList !== null) {
        const frame = untracked(() => this.state.rushFrame());
        if (Math.abs(frame - fromList) <= this.state.rushFps()) return;
      }
      if (index === null) return;
      const row = this.host.nativeElement.querySelector<HTMLElement>(
        `[data-point-index="${index}"]`,
      );
      const header =
        this.host.nativeElement.querySelector<HTMLElement>('.list-header');
      if (row) centerInScrollParent(row, header?.offsetHeight ?? 0);
    });
  }

  ngOnChanges(changes: SimpleChanges): void {
    if (changes['cut']) {
      // What has not left yet belongs to the previous cut.
      const previous = changes['cut'].previousValue as Cut | null;
      if (previous && this.saveTimer) this.saveNow(previous);
      this.valid.set(this.cut?.valid ?? true);
      this.loadJson();
    }
  }

  /**
   * Asks for a preview again after each slider move.
   *
   * Waiting a short moment rather than firing at each pixel: re-decoding
   * costs a numpy pass, not a GPU, but a slider sends dozens of events per
   * second.
   */
  onDecodeChange<K extends keyof DecodeSettings>(
    key: K,
    value: DecodeSettings[K],
  ): void {
    this.decode.set({ ...this.decode(), [key]: value });
    if (this.decodeTimer) clearTimeout(this.decodeTimer);
    this.decodeTimer = setTimeout(() => this.previewDecode(), 250);
  }

  /** Drops the preview and brings back the proposal's thresholds. */
  onDecodeReset(): void {
    if (this.decodeTimer) clearTimeout(this.decodeTimer);
    this.decode.set(proposedDecode(this.payload()?.comment));
    this.decodePreview.set(null);
    this.state.previewPoints.set([]);
  }

  /**
   * Writes the preview into the cut.
   *
   * It is the only destructive gesture of this panel: it replaces the list
   * of points, hand corrections included, hence the separate button.
   */
  onDecodeApply(): void {
    if (!this.cut) return;
    // The preview replaces the list: a pending change would be written over
    // it.
    this.cancelAutosave();
    this.decodePending.set(true);
    this.cutService.redecode(this.cut, this.decode(), true).subscribe({
      next: () => {
        this.decodePending.set(false);
        this.decodePreview.set(null);
        this.state.previewPoints.set([]);
        // Ctrl+Z ramene la liste d'avant, corrections manuelles comprises.
        this.loadJson(true);
      },
      error: (e) => {
        this.decodePending.set(false);
        console.error('Re-decoding failed', e);
      },
    });
  }

  private previewDecode(): void {
    if (!this.cut) return;
    this.decodePending.set(true);
    this.cutService.redecode(this.cut, this.decode()).subscribe({
      next: (result) => {
        this.decodePending.set(false);
        if (this.state.activeCut()?.pk !== this.cut?.pk) return;
        this.decodePreview.set({
          segments: result.segments,
          kept: result.stats.kept,
          snapped: result.snapped,
        });
        this.state.previewPoints.set(
          result.points.map((point) => ({ in: point.in, out: point.out })),
        );
      },
      error: (e) => {
        this.decodePending.set(false);
        console.error('Re-decoding preview failed', e);
      },
    });
  }

  protected readonly renderOptions = RENDER_OPTIONS;

  /**
   * The state of a render option. An option missing from the file is worth
   * its default, the one the render also applies: the box says what will
   * come out.
   */
  renderOption(option: RenderOption): boolean {
    const value = this.payload()?.display?.[option.key];
    return typeof value === 'boolean' ? value : option.fallback;
  }

  /**
   * Checks or unchecks an option. Written into the cut like the rest: it
   * only goes to the render once saved.
   */
  /** Marks the cut as reviewed, or not. */
  onReviewedChange(checked: boolean): void {
    const payload = this.payload();
    if (!payload) return;
    this.reviewedByHand = true;
    this.payload.set({ ...payload, reviewed: checked });
    this.changed(false);
  }

  /**
   * The channel whose theme dresses the overlays. Written into the cut like
   * the other options; it is also where the render is sent by default.
   */
  themeChannel(): number | null {
    const value = this.payload()?.display?.['channel'];
    return typeof value === 'number' ? value : this.defaultTheme();
  }

  onThemeChange(channel: number | null): void {
    const payload = this.payload();
    if (!payload) return;
    const display = { ...(payload.display ?? {}) };
    if (channel === null) delete display['channel'];
    else {
      display['channel'] = channel;
      this.uploadChannel.set(channel);
    }
    this.payload.set({ ...payload, display });
    this.changed(false);
  }

  onRenderOptionChange(option: RenderOption, checked: boolean): void {
    const payload = this.payload();
    if (!payload) return;
    this.payload.set({
      ...payload,
      display: { ...(payload.display ?? {}), [option.key]: checked },
    });
    this.changed(false);
  }

  onSave(): void {
    this.saveNow();
  }

  /** Defait la derniere modification. */
  undo(): void {
    this.restore(this.history.undo());
  }

  /** Redoes what was just undone. */
  redo(): void {
    this.restore(this.history.redo());
  }

  /**
   * Ctrl+Z undoes, Ctrl+Shift+Z and Ctrl+Y redo, for the cut of the open tab.
   * In a field one types into, the key stays with the field.
   */
  @HostListener('document:keydown', ['$event'])
  onHistoryKey(event: KeyboardEvent): void {
    if (!(event.ctrlKey || event.metaKey) || event.altKey) return;
    const key = event.key.toLowerCase();
    const isUndo = key === 'z' && !event.shiftKey;
    const isRedo = (key === 'z' && event.shiftKey) || key === 'y';
    if (!isUndo && !isRedo) return;
    if (event.defaultPrevented || isTextField(event.target)) return;
    if (this.state.activeCut()?.pk !== this.cut?.pk || !this.payload()) return;
    event.preventDefault();
    if (isUndo) this.undo();
    else this.redo();
  }

  /** Warns before leaving the page with changes not sent yet. */
  @HostListener('window:beforeunload', ['$event'])
  onBeforeUnload(event: BeforeUnloadEvent): void {
    if (this.saveStatus() === 'saved') return;
    this.saveNow();
    event.preventDefault();
  }

  /**
   * Records a change: in the history, then for saving.
   *
   * `merge` false for a gesture (a click, a row added): it is undone on its
   * own, even when made right after a keystroke.
   */
  private changed(merge = true): void {
    if (!this.history.record(this.snapshot(), Date.now(), merge)) return;
    this.scheduleSave();
  }

  /** What the history keeps of the cut: what the editor can change. */
  private snapshot(): string {
    const payload = this.payload();
    return JSON.stringify({
      points: payload?.points ?? [],
      overlays: payload?.overlays ?? [],
      display: payload?.display ?? null,
      reviewed: payload?.reviewed ?? false,
    });
  }

  /** Puts the cut back in a state of the history, and saves it. */
  private restore(snapshot: string | null): void {
    const payload = this.payload();
    if (snapshot === null || !payload) return;
    const state = JSON.parse(snapshot);
    this.payload.set({
      ...payload,
      points: state.points,
      overlays: state.overlays,
      display: state.display ?? undefined,
      reviewed: state.reviewed,
    });
    this.rebuildRows();
    this.publishPoints();
    this.scheduleSave();
  }

  private scheduleSave(): void {
    this.saveStatus.set('pending');
    if (this.saveTimer) clearTimeout(this.saveTimer);
    this.saveTimer = setTimeout(() => this.saveNow(), AUTOSAVE_DELAY_MS);
  }

  private cancelAutosave(): void {
    if (this.saveTimer) clearTimeout(this.saveTimer);
    this.saveTimer = null;
    if (!this.saving) this.saveStatus.set('saved');
  }

  /**
   * Sends the cut as it is. An upload already on its way is waited for: two
   * crossed requests could arrive out of order, and the older one win.
   */
  private saveNow(cut: Cut | null = this.cut): void {
    if (this.saveTimer) clearTimeout(this.saveTimer);
    this.saveTimer = null;
    this.markReviewedWhenScored();
    const json = this.buildJson();
    if (!cut || !json) return;
    if (this.saving) {
      this.saveAgain = true;
      return;
    }
    this.saving = true;
    this.saveStatus.set('saving');
    this.cutService.update(cut, { json_file: json } as Partial<Cut>).subscribe({
      next: () => this.saved(cut),
      error: (e) => {
        this.saving = false;
        this.saveAgain = false;
        this.saveStatus.set('error');
        console.error('Saving the cut failed', e);
      },
    });
  }

  /**
   * Ticks "reviewed" on save when the last point has its side: sides are
   * filled from the first point to the last. Not after a choice made by hand
   * in the box.
   */
  private markReviewedWhenScored(): void {
    const payload = this.payload();
    if (!payload || payload.reviewed || this.reviewedByHand) return;
    if (lastPointScored(payload.points)) {
      this.payload.set({ ...payload, reviewed: true });
    }
  }

  private saved(cut: Cut): void {
    this.saving = false;
    if (this.saveAgain) {
      this.saveAgain = false;
      this.saveNow(cut);
    } else if (!this.saveTimer) {
      this.saveStatus.set('saved');
    }
  }

  /**
   * Sorts the list by timecode, and writes it into the file.
   *
   * The order of the points is the edit's: ffmpeg concatenates in the order
   * of the list, not in that of the timecodes. Sorting here therefore does
   * both at once — putting the list back in order and the edit back in order.
   */
  /** The scoreboard's score before each point of the list. */
  readonly boardStates = computed(() => {
    const payload = this.payload();
    if (!payload) return [];
    const events = payload.overlays.filter(
      (overlay): overlay is ScoreEventOverlay =>
        overlay.type === 'SideSwitch' || overlay.type === 'SetEnd',
    );
    return buildStates(payload.points, events, this.state.startScore());
  });

  /**
   * The score shown next to a point: the one the action starts with, like a
   * real scoreboard during play.
   */
  scoreFor(row: Row): string {
    if (row.kind !== 'point') return '';
    const state = stateAt(this.boardStates(), row.index);
    return `${state.leftScore} – ${state.rightScore}`;
  }

  onFix(): void {
    this.sortPayload();
    this.rebuildRows();
    this.onPointEdited(false);
  }

  /** Sorts the points by `in` and the overlays by `tc`, in place. */
  private sortPayload(): void {
    const payload = this.payload();
    if (!payload) return;
    const points = [...payload.points].sort((a, b) => a.in - b.in);
    const overlays = [...payload.overlays].sort(
      (a, b) => overlayFrame(a) - overlayFrame(b),
    );
    this.payload.set({ ...payload, points, overlays });
  }

  /** Recomputes the list shown from the payload. */
  private rebuildRows(): void {
    const payload = this.payload();
    if (!payload) {
      this.rows.set([]);
      return;
    }
    const rows: Row[] = [
      ...payload.points.map((point, index) => ({
        kind: 'point' as const,
        point,
        index,
      })),
      ...payload.overlays.map((overlay) => ({
        kind: 'event' as const,
        overlay,
      })),
    ];
    rows.sort((a, b) => rowFrame(a) - rowFrame(b));
    this.rows.set(rows);
  }

  /** Adds an event, placed at the player's current frame. */
  addEvent(type: TimedOverlay['type']): void {
    const payload = this.payload() ?? { points: [], overlays: [] };
    const tc = Math.max(Math.round(this.state.rushFrame()), 0);
    const overlay: TimedOverlay =
      type === 'Warning'
        ? { type: 'Warning', warning_type: '', text: '', tc, length: 300 }
        : type === 'FalseStart'
          ? { type: 'FalseStart', tc, text: '' }
          : { type, tc };
    this.payload.set({ ...payload, overlays: [...payload.overlays, overlay] });
    // Sort right away: each point's score reads in timecode order, and an
    // event laid in the middle must count from now on.
    this.sortPayload();
    this.rebuildRows();
    this.changed(false);
  }

  /** The readable name of an event that does not draw. */
  eventLabel(type: TimedOverlay['type']): string {
    if (type === 'SideSwitch') return this.i18n.t('events.sideSwitch');
    if (type === 'SetEnd') return this.i18n.t('events.setEnd');
    if (type === 'FalseStart') return this.i18n.t('events.falseStart');
    return type;
  }

  /** Sets an event on the player's current frame. */
  setEventFromCurrentFrame(overlay: TimedOverlay): void {
    overlay.tc = Math.max(Math.round(this.state.rushFrame()), 0);
    this.onPointEdited(false);
  }

  /** Removes a row, point or event. */
  removeRow(row: Row): void {
    const payload = this.payload();
    if (!payload) return;
    if (row.kind === 'point') {
      this.payload.set({
        ...payload,
        points: payload.points.filter((point) => point !== row.point),
      });
    } else {
      this.payload.set({
        ...payload,
        overlays: payload.overlays.filter((overlay) => overlay !== row.overlay),
      });
    }
    this.rebuildRows();
    this.onPointEdited(false);
  }

  onRender(): void {
    if (!this.cut?.pk) return;
    const preset = this.queuePreset || 'medium';
    const master = preset === 'high_av1' && this.withMaster;
    const channel = this.uploadChannel();
    // « No channel » is the choice not to upload the master.
    const upload =
      master && channel !== null
        ? { channel, privacy: this.uploadPrivacy() }
        : undefined;
    this.queueMessage.set('');
    this.cutService
      .render_cut(this.cut, {
        preset,
        to_queue: true,
        youtube: master,
        upload,
      })
      .subscribe({
        next: () =>
          this.queueMessage.set(
            this.i18n.t(upload ? 'cutDetail.queuedUpload' : 'cutDetail.queued'),
          ),
        error: (e) => {
          // Nothing was queued: the upload was refused before the render.
          this.queueMessage.set(
            this.i18n.t(uploadRefusalKey(uploadRefusal(e).code)),
          );
          console.error('Rendering the cut failed', e);
        },
      });
  }

  addPoint(): void {
    const payload = this.payload();
    if (!payload) {
      this.payload.set({ points: [], overlays: [] });
      return;
    }
    const at = Math.max(Math.round(this.state.rushFrame()), 0);
    this.payload.set({
      ...payload,
      points: [...payload.points, { in: at, out: at, point: 'nopoint' }],
    });
    this.sortPayload();
    this.rebuildRows();
    this.changed(false);
  }

  /**
   * `ngModel` writes into the point in place: the `payload` signal keeps its
   * identity, so the timeline must be told by hand. A keystroke passes
   * `merge`: the digits of one timecode are undone together.
   */
  onPointEdited(merge = true): void {
    this.publishPoints();
    this.changed(merge);
  }

  formatTimecode(frameValue: number): string {
    if (!Number.isFinite(frameValue) || frameValue < 0) return '00:00:00:00';
    const fps = this.nominalRushFps();
    const totalFrames = Math.floor(frameValue);
    const totalSeconds = Math.floor(totalFrames / fps);
    const hours = Math.floor(totalSeconds / 3600);
    const minutes = Math.floor(totalSeconds / 60) % 60;
    const seconds = totalSeconds % 60;
    const frames = totalFrames % fps;
    return `${hours.toString().padStart(2, '0')}:${minutes
      .toString()
      .padStart(2, '0')}:${seconds.toString().padStart(2, '0')}:${frames
      .toString()
      .padStart(2, '0')}`;
  }

  formatDurationFrames(startFrame: number, endFrame: number): string {
    if (!Number.isFinite(startFrame) || !Number.isFinite(endFrame))
      return '00:00:00';
    const fps = this.nominalRushFps();
    const totalFrames = Math.max(
      0,
      Math.floor(endFrame) - Math.floor(startFrame),
    );
    const totalSeconds = Math.floor(totalFrames / fps);
    const minutes = Math.floor(totalSeconds / 60);
    const seconds = totalSeconds % 60;
    const frames = totalFrames % fps;
    return `${minutes.toString().padStart(2, '0')}:${seconds
      .toString()
      .padStart(2, '0')}:${frames.toString().padStart(2, '0')}`;
  }

  setFromCurrentFrame(point: Point, field: 'in' | 'out'): void {
    const frame = this.state.rushFrame();
    if (!Number.isFinite(frame as number)) return;
    point[field] = Math.max(0, Math.floor(frame as number));
    this.onPointEdited(false);
  }

  private publishPoints(): void {
    if (this.state.activeCut()?.pk !== this.cut?.pk) return;
    const payload = this.payload();
    this.state.activeCutPoints.set([...(payload?.points ?? [])]);
    this.state.activeCutEvents.set(timelineEvents(payload?.overlays ?? []));
    this.state.reviewMarkers.set(this.reviewRows());
  }

  /**
   * The rush's fps rounded to an integer: the timecodes show a frame
   * counter, which must stay whole even on 59.94.
   */
  private nominalRushFps(): number {
    return Math.max(1, Math.round(this.state.rushFps()));
  }

  /**
   * Dead time between the end of this point and the start of the next, as
   * mm:ss:ff. `null` on the last point: there is no next one.
   */
  gapToNext(index: number): string | null {
    const payload = this.payload();
    if (!payload) return null;
    const current = payload.points[index];
    const next = payload.points[index + 1];
    if (!current || !next) return null;
    return this.formatDurationFrames(current.out, next.in);
  }

  setHoveredPoint(index: number | null): void {
    this.hoveredPoint.set(index);
  }

  /** What the model proposes for this point, or null if it says nothing. */
  suggestion(point: Point): CutSideGuess | null {
    return suggestionForPoint(this.payload()?.comment?.sides, point);
  }

  /** Index of a suggestion's position, to place its thumb. */
  suggestionPosition(side: CutSideGuess): number {
    const index = POINT_OPTIONS.findIndex(
      (option) => option.value === side.point,
    );
    return index < 0 ? 1 : index;
  }

  /** A suggestion's tooltip: the side, and how much the model believes it. */
  suggestionTitle(side: CutSideGuess): string {
    const camp = this.i18n.t(
      side.point === 'left' ? 'cutDetail.left' : 'cutDetail.right',
    );
    const confidence = Math.round((side.confidence ?? 0) * 100);
    return this.i18n.t('cutDetail.suggestionTitle', { camp, confidence });
  }

  /**
   * Takes the model's suggestion into the point's selector, like a click on
   * that side.
   */
  acceptSuggestion(point: Point, side: CutSideGuess): void {
    point.point = side.point;
    this.onPointEdited(false);
  }

  /** Index of the selector's active position, to place the thumb. */
  pointPosition(point: Point): number {
    const value = point.point ?? 'nopoint';
    const index = POINT_OPTIONS.findIndex((option) => option.value === value);
    return index < 0 ? 1 : index;
  }

  onSeekToFrame(frameValue: number): void {
    if (!Number.isFinite(frameValue)) return;
    const frame = Math.max(0, Math.floor(frameValue));
    this.listSeekFrame = frame;
    this.seekToFrame.emit(frame);
  }

  isInInvalid(index: number): boolean {
    const payload = this.payload();
    if (!payload) return false;
    if (index <= 0) return false;
    const current = payload.points[index];
    const prev = payload.points[index - 1];
    const currentIn = Number(current?.in ?? NaN);
    const prevOut = Number(prev?.out ?? NaN);
    if (!Number.isFinite(currentIn) || !Number.isFinite(prevOut)) return false;
    return currentIn < prevOut;
  }

  isOutInvalid(index: number): boolean {
    const payload = this.payload();
    if (!payload) return false;
    const current = payload.points[index];
    const next = payload.points[index + 1];
    if (!next) return false;
    const currentOut = Number(current?.out ?? NaN);
    const nextIn = Number(next?.in ?? NaN);
    if (!Number.isFinite(currentOut) || !Number.isFinite(nextIn)) return false;
    return currentOut > nextIn;
  }

  isRangeInvalid(point: Point): boolean {
    const start = Number(point?.in ?? NaN);
    const end = Number(point?.out ?? NaN);
    if (!Number.isFinite(start) || !Number.isFinite(end)) return false;
    return start > end;
  }

  /**
   * Loads the cut's file. `keepHistory` keeps a way back to the previous
   * list: an applied re-decoding is undone like a change.
   */
  private loadJson(keepHistory = false): void {
    this.cancelAutosave();
    this.payload.set(null);
    this.parseError.set(null);
    const path = this.cut?.json_file?.trim();
    if (!path || !this.isFetchablePath(path)) return;

    // The file is rewritten in place: without the parameter, the browser
    // could return the version it already has.
    const url = `${path}${path.includes('?') ? '&' : '?'}t=${Date.now()}`;
    this.http.get(url, { responseType: 'text' }).subscribe({
      next: (text) => queueMicrotask(() => this.parseJson(text, keepHistory)),
      error: (e) => {
        this.parseError.set(
          e?.message ? String(e.message) : this.i18n.t('queue.loadError'),
        );
      },
    });
  }

  private parseJson(content: string, keepHistory = false): void {
    if (!content?.trim()) return;

    try {
      const raw = JSON.parse(content);
      const points = Array.isArray(raw?.points) ? raw.points : [];
      const overlays = Array.isArray(raw?.overlays) ? raw.overlays : [];
      // Another cut: its "reviewed" choice was not made by hand yet.
      if (!keepHistory) this.reviewedByHand = false;
      // The channel that dresses the cut is where it goes by default.
      const themed = raw?.display?.channel;
      if (!keepHistory && typeof themed === 'number') {
        this.uploadChannel.set(themed);
      }

      this.payload.set({
        points: points
          .filter((p: any) => p && typeof p === 'object')
          .map((p: any) => ({
            in: Number(p.in),
            out: Number(p.out),
            point: p.point,
          }))
          .filter(
            (p: Point) => Number.isFinite(p.in) && Number.isFinite(p.out),
          ),
        comment:
          raw?.comment && typeof raw.comment === 'object'
            ? (raw.comment as CutComment)
            : undefined,
        display:
          raw?.display &&
          typeof raw.display === 'object' &&
          !Array.isArray(raw.display)
            ? (raw.display as Record<string, unknown>)
            : undefined,
        reviewed: raw?.reviewed === true,
        overlays: overlays
          .filter((o: any) => o && typeof o === 'object')
          .map((o: any) => this.normalizeOverlay(o))
          .filter((o: Overlay | null) => !!o) as Overlay[],
      });
      this.sortPayload();
      this.rebuildRows();
      if (keepHistory) this.history.record(this.snapshot(), Date.now(), false);
      else this.history.reset(this.snapshot());
      // The sliders start from the proposal's thresholds, those of its run.
      this.decode.set(proposedDecode(this.payload()?.comment));
    } catch (e: any) {
      this.parseError.set(e?.message ? String(e.message) : 'Invalid JSON');
    }
  }

  /**
   * Recognises an overlay by its `type`, falling back on its fields for
   * files written before the types existed.
   */
  private normalizeOverlay(raw: any): Overlay | null {
    const type = String(raw?.type ?? '');

    if (type === 'SideSwitch' || type === 'SetEnd') {
      const tc = Number(raw.tc);
      return Number.isFinite(tc) ? { type, tc } : null;
    }

    if (type === 'FalseStart') {
      const tc = Number(raw.tc);
      return Number.isFinite(tc)
        ? { type, tc, text: String(raw.text ?? '') }
        : null;
    }

    // What the game is lives on the game: an old info block is ignored, and
    // disappears from the file at the next save.
    if (type === 'GameInfo' || type === 'TeamIntroduction') return null;

    if (
      type === 'Warning' ||
      raw.warning_type !== undefined ||
      raw.text !== undefined ||
      raw.tc !== undefined
    ) {
      return {
        type: 'Warning',
        warning_type: String(raw.warning_type ?? ''),
        text: String(raw.text ?? ''),
        tc: Number(raw.tc ?? 0),
        length: raw.length !== undefined ? Number(raw.length) : undefined,
      };
    }

    return null;
  }

  private isFetchablePath(path: string): boolean {
    return path.startsWith('http') || path.startsWith('/');
  }

  private buildJson(): string {
    const payload = this.payload();
    if (!payload) return '';
    return JSON.stringify(
      {
        points: payload.points,
        overlays: payload.overlays,
        ...(payload.comment ? { comment: payload.comment } : {}),
        ...(payload.display ? { display: payload.display } : {}),
        ...(payload.reviewed ? { reviewed: true } : {}),
      },
      null,
      2,
    );
  }
}

/**
 * Scrolls the nearest scrolling parent so that `element` is in the middle,
 * without touching the page: `scrollIntoView` would also scroll the window,
 * and the player with it. `topInset` is the height hidden at the top by a
 * sticky bar: centre in what stays visible below.
 */
function centerInScrollParent(element: HTMLElement, topInset = 0): void {
  let parent = element.parentElement;
  while (parent) {
    const overflow = getComputedStyle(parent).overflowY;
    if (
      (overflow === 'auto' || overflow === 'scroll') &&
      parent.scrollHeight > parent.clientHeight
    ) {
      break;
    }
    parent = parent.parentElement;
  }
  if (!parent) return;
  const offset =
    element.getBoundingClientRect().top -
    parent.getBoundingClientRect().top +
    parent.scrollTop;
  const visible = parent.clientHeight - topInset;
  parent.scrollTo({
    top: offset - topInset - (visible - element.offsetHeight) / 2,
    behavior: 'smooth',
  });
}

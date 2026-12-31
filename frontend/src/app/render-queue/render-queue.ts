import {
  Component,
  computed,
  DestroyRef,
  ElementRef,
  HostListener,
  inject,
  OnInit,
  signal,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormsModule } from '@angular/forms';
import { forkJoin, interval } from 'rxjs';
import { TableModule } from 'primeng/table';
import { TagModule } from 'primeng/tag';
import { ButtonModule } from 'primeng/button';
import { SelectModule } from 'primeng/select';
import { InputTextModule } from 'primeng/inputtext';
import { TooltipModule } from 'primeng/tooltip';
import { Popover, PopoverModule } from 'primeng/popover';
import {
  JobEstimate,
  RenderForecast,
  RenderQueueItem,
} from '../core/models/models';
import { RenderQueueService } from '../core/services/misc-hateoas-models.service';
import { TranslocoPipe } from '@jsverse/transloco';
import { I18nService, Msg } from '../core/i18n/i18n.service';
import { MsgPipe } from '../core/i18n/msg.pipe';
import { AppDatePipe } from '../core/i18n/locale.pipes';

/**
 * A job's duration in seconds: from start to end, or until `now` if it is
 * still running. Null if it has not started.
 */
export function jobSeconds(
  item: {
    started_at?: string | null;
    finished_at?: string | null;
    status: string;
  },
  now: number = Date.now(),
): number | null {
  if (!item.started_at) return null;
  const start = new Date(item.started_at).getTime();
  const end = item.finished_at
    ? new Date(item.finished_at).getTime()
    : item.status === 'RUNNING'
      ? now
      : null;
  if (end === null) return null;
  return Math.max(0, Math.round((end - start) / 1000));
}

/** A duration as h:mm:ss, or m:ss under the hour. */
export function formatDuration(seconds: number | null): string {
  if (seconds === null) return '-';
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = String(seconds % 60).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${s}` : `${m}:${s}`;
}

/** What is expected of a job: when it starts, when it ends. */
export type Prediction = {
  start: number;
  end: number;
  seconds: number;
  basis: JobEstimate['basis'];
  samples: number;
  /** The job has already run longer than expected. */
  overdue: boolean;
};

/**
 * Puts the expected durations end to end, in the worker's order. The running
 * job ends at its start plus its expected duration, or now if it has already
 * passed it; each waiting job starts when the previous one ends. A job
 * without an expected duration has no prediction, and does not shift the
 * following ones.
 */
export function predictTimeline(
  items: RenderQueueItem[],
  forecast: RenderForecast | null,
  now: number = Date.now(),
): Map<number, Prediction> {
  const predictions = new Map<number, Prediction>();
  if (!forecast) return predictions;
  const byPk = new Map(items.map((item) => [item.pk, item]));
  let cursor = now;
  for (const pk of forecast.order) {
    const item = byPk.get(pk);
    const estimate = forecast.jobs[String(pk)];
    if (!item || !estimate || estimate.seconds === null) continue;
    const running = item.status === 'RUNNING' && !!item.started_at;
    if (!running && !PENDING.includes(item.status)) continue;
    const start = running ? new Date(item.started_at!).getTime() : cursor;
    const due = start + estimate.seconds * 1000;
    const overdue = running && due < now;
    const end = overdue ? now : due;
    predictions.set(pk, {
      start,
      end,
      seconds: estimate.seconds,
      basis: estimate.basis,
      samples: estimate.samples,
      overdue,
    });
    cursor = end;
  }
  return predictions;
}

/** What a prediction rests on, in words for the tooltip. */
export function predictionText(prediction: Prediction): Msg {
  return {
    key: prediction.overdue ? 'queue.predictionOverdue' : 'queue.prediction',
    params: {
      duration: formatDuration(prediction.seconds),
      basis:
        prediction.basis === 'history'
          ? {
              key: 'queue.basisHistory',
              params: { count: prediction.samples },
            }
          : { key: 'queue.basisDefault' },
    },
  };
}

/** Chaque statut du serveur, dit en clair. */
export const STATUS_LABELS: Record<string, string> = {
  CREATED: 'queue.status.created',
  WAITING: 'queue.status.waiting',
  RUNNING: 'queue.status.running',
  DONE: 'queue.status.done',
  FAILED: 'queue.status.failed',
};

export type RowAction = {
  kind: 'run' | 'reset';
  label: string;
  title: string;
};

/**
 * A row's actions, by its status: run what is not, take out what waits, stop
 * what runs, set a failure back to « not started » without touching its
 * priority. A finished job has none: the selection and « Run » redo it if
 * needed.
 */
export function rowActions(status: string | null | undefined): RowAction[] {
  switch (status) {
    case 'CREATED':
      return [{ kind: 'run', label: 'queue.run', title: 'queue.runTitle' }];
    case 'WAITING':
      return [
        {
          kind: 'reset',
          label: 'queue.unqueue',
          title: 'queue.unqueueTitle',
        },
      ];
    case 'RUNNING':
      return [
        {
          kind: 'reset',
          label: 'queue.stop',
          title: 'queue.stopTitle',
        },
      ];
    case 'FAILED':
      // Set back to « not started », at its priority: it will go again in turn.
      return [
        {
          kind: 'reset',
          label: 'queue.retry',
          title: 'queue.retryTitle',
        },
      ];
    default:
      return [];
  }
}

/** The colour of each status's tag, in PrimeNG's vocabulary. */
export const STATUS_SEVERITY: Record<
  string,
  'success' | 'info' | 'warn' | 'danger' | 'secondary'
> = {
  DONE: 'success',
  RUNNING: 'info',
  WAITING: 'warn',
  FAILED: 'danger',
  CREATED: 'secondary',
};

/**
 * The order of the queue, top to bottom: what is done, what runs, what
 * waits its turn, then the failures. The worker takes the queued jobs and
 * those not started together: they share a rank.
 */
export const STATUS_ORDER = ['DONE', 'RUNNING', 'WAITING', 'CREATED', 'FAILED'];
const PENDING = ['WAITING', 'CREATED'];

/** Les priorites, de 0 (passe en premier) a 5 (en dernier). */
export const PRIORITIES = [0, 1, 2, 3, 4, 5].map((value) => ({
  value,
  label: String(value),
}));

/** A priority can change as long as the job has not run or has failed. */
export function priorityEditable(status: string): boolean {
  return status === 'CREATED' || status === 'WAITING' || status === 'FAILED';
}

/** A row of the table: the job, and the values filtered and sorted. */
export type QueueRow = RenderQueueItem & {
  gameLabel: string;
  cutLabel: string;
  statusLabel: string;
  startedTime: number;
  finishedTime: number;
  /** Its place in the queue: its status, then the time that counts for it. */
  queueOrder: number;
};

const time = (iso?: string) => (iso ? new Date(iso).getTime() : 0);

/**
 * A job's place in the queue. The finished ones from oldest to newest, so
 * that the last finished touches the running one; the waiting jobs in the
 * order the worker will take them: by priority, then by creation.
 */
export function queueOrder(item: RenderQueueItem): number {
  const pending = PENDING.includes(item.status);
  const rank = pending
    ? STATUS_ORDER.indexOf('WAITING')
    : STATUS_ORDER.indexOf(item.status);
  const priority = pending ? (item.priority ?? 3) : 0;
  const when =
    item.status === 'DONE' || item.status === 'FAILED'
      ? time(item.finished_at) || time(item.created_at)
      : item.status === 'RUNNING'
        ? time(item.started_at)
        : time(item.created_at);
  // The rank dominates, then the priority: 1e13 ms exceeds any date of this
  // century.
  return (
    (rank < 0 ? STATUS_ORDER.length : rank) * 1e14 + priority * 1e13 + when
  );
}

export function toRow(
  item: RenderQueueItem,
  /** Translates a key; the key itself by default. */
  t: (key: string) => string = (key) => key,
): QueueRow {
  return {
    ...item,
    gameLabel: String(item.game_name ?? item.game ?? '-'),
    cutLabel: String(item.cut_name ?? item.cut ?? '-'),
    statusLabel: STATUS_LABELS[item.status]
      ? t(STATUS_LABELS[item.status])
      : item.status,
    startedTime: time(item.started_at),
    finishedTime: time(item.finished_at),
    queueOrder: queueOrder(item),
  };
}

@Component({
  selector: 'app-render-queue',
  standalone: true,
  imports: [
    TranslocoPipe,
    MsgPipe,
    AppDatePipe,
    FormsModule,
    TableModule,
    TagModule,
    ButtonModule,
    SelectModule,
    InputTextModule,
    TooltipModule,
    PopoverModule,
  ],
  templateUrl: './render-queue.html',
  styleUrl: './render-queue.css',
})
export class RenderQueueComponent implements OnInit {
  readonly rows = signal<QueueRow[]>([]);
  /** Les lignes cochees, gardees par PrimeNG. */
  selectedRows: QueueRow[] = [];
  readonly loading = signal(false);
  readonly error = signal<string | null>(null);
  readonly rowActions = rowActions;
  readonly priorities = PRIORITIES;
  readonly priorityEditable = priorityEditable;
  readonly severity = STATUS_SEVERITY;
  private readonly i18n = inject(I18nService);
  readonly statusOptions = computed(() =>
    Object.entries(STATUS_LABELS).map(([value, label]) => ({
      value,
      label: this.i18n.t(label),
    })),
  );
  /** The number of jobs of each status, above the table. */
  readonly summary = computed(() => {
    const counts: Record<string, number> = {};
    for (const row of this.rows()) {
      counts[row.status] = (counts[row.status] ?? 0) + 1;
    }
    return this.statusOptions()
      .filter((option) => counts[option.value])
      .map((option) => `${counts[option.value]} ${option.label.toLowerCase()}`)
      .join(' · ');
  });

  /** L'heure, relue chaque seconde : la duree d'un job en cours avance. */
  readonly now = signal(Date.now());
  /** The durations expected by the server, read with the queue. */
  readonly forecast = signal<RenderForecast | null>(null);
  /** Expected start and end of the unfinished jobs, recomputed each second. */
  readonly predictions = computed(() =>
    predictTimeline(this.rows(), this.forecast(), this.now()),
  );
  /** When the queue should be empty: the end of the last expected job. */
  readonly queueEnd = computed(() => {
    let end: number | null = null;
    for (const prediction of this.predictions().values()) {
      end = Math.max(end ?? 0, prediction.end);
    }
    return end;
  });
  readonly predictionText = predictionText;
  readonly formatDuration = formatDuration;
  /** The command or error opened in the bubble, to read and copy. */
  readonly detailShown = signal<{ titleKey: string; text: string } | null>(
    null,
  );
  readonly copied = signal(false);

  /**
   * Opens a command or an error in a bubble under the clicked cell. A click
   * while a bubble is open only closes it, even on another cell.
   */
  openDetail(
    event: Event,
    titleKey: string,
    text: string,
    popover: Popover,
  ): void {
    if (popover.overlayVisible) {
      popover.hide();
      return;
    }
    this.detailShown.set({ titleKey, text });
    this.copied.set(false);
    popover.show(event, event.currentTarget);
  }

  copyDetail(): void {
    const text = this.detailShown()?.text;
    if (!text) return;
    void navigator.clipboard?.writeText(text).then(() => this.copied.set(true));
  }
  private destroyRef = inject(DestroyRef);
  private host = inject<ElementRef<HTMLElement>>(ElementRef);
  private renderQueueService = inject(RenderQueueService);
  /** On the first load, the queue opens on the running job. */
  private scrolledToRunning = false;

  durationText(item: RenderQueueItem): string {
    return formatDuration(jobSeconds(item, this.now()));
  }

  prediction(item: RenderQueueItem): Prediction | undefined {
    return this.predictions().get(item.pk);
  }

  /**
   * The wheel scrolls the list wherever the mouse is: the page does not
   * scroll, only the list has a bar, and a wheel over the margins, the
   * toolbar or the header did nothing. Open drop-down lists keep their own
   * scrolling.
   */
  @HostListener('window:wheel', ['$event'])
  onWheel(event: WheelEvent): void {
    const target = event.target as Element | null;
    const scroller = this.host.nativeElement.querySelector<HTMLElement>(
      '.p-datatable-table-container',
    );
    if (!scroller || (target && scroller.contains(target))) return;
    if (
      target?.closest('.p-overlay, .p-select-overlay, .p-select-list-container')
    )
      return;
    const line = event.deltaMode === WheelEvent.DOM_DELTA_LINE ? 40 : 1;
    scroller.scrollBy({ top: event.deltaY * line, left: event.deltaX * line });
  }

  ngOnInit(): void {
    interval(1000)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe(() => this.now.set(Date.now()));
    this.refresh();
  }

  refresh(): void {
    this.loading.set(true);
    this.error.set(null);
    this.renderQueueService.list().subscribe({
      next: (items) => {
        this.rows.set(
          items.map((item) => toRow(item, (key) => this.i18n.t(key))),
        );
        const kept = new Set(items.map((item) => item.pk));
        this.selectedRows = this.selectedRows.filter((row) => kept.has(row.pk));
        if (!this.scrolledToRunning) {
          this.scrolledToRunning = true;
          setTimeout(() =>
            document
              .getElementById('running-job')
              ?.scrollIntoView({ block: 'center' }),
          );
        }
      },
      error: (e) => {
        this.error.set(
          e?.message ? String(e.message) : this.i18n.t('queue.loadError'),
        );
        this.loading.set(false);
      },
      complete: () => this.loading.set(false),
    });
    // Apart: the server may have to probe new rushes, the list does not wait
    // for it.
    this.renderQueueService.forecast().subscribe({
      next: (forecast) => this.forecast.set(forecast),
      error: () => this.forecast.set(null),
    });
  }

  onRowAction(item: RenderQueueItem, kind: RowAction['kind']): void {
    const call =
      kind === 'run'
        ? this.renderQueueService.run(item)
        : this.renderQueueService.reset(item);
    call.subscribe({
      next: () => this.refresh(),
      error: (e) =>
        this.error.set(
          e?.message ? String(e.message) : this.i18n.t('queue.runError'),
        ),
    });
  }

  /** Changes a job's priority, then reads the queue again: its place changes. */
  onPriority(item: RenderQueueItem, priority: number): void {
    if (priority === item.priority) return;
    this.renderQueueService.update(item, { priority }).subscribe({
      next: () => this.refresh(),
      error: (e) =>
        this.error.set(
          e?.message ? String(e.message) : this.i18n.t('queue.priorityError'),
        ),
    });
  }

  onDelete(item: RenderQueueItem): void {
    this.renderQueueService.delete(item).subscribe({
      next: () => this.refresh(),
      error: (e) =>
        this.error.set(
          e?.message ? String(e.message) : this.i18n.t('queue.deleteError'),
        ),
    });
  }

  onBulk(kind: 'run' | 'reset' | 'delete'): void {
    const targets = this.selectedRows;
    if (!targets.length) return;
    this.loading.set(true);
    forkJoin(
      targets.map((item) =>
        kind === 'run'
          ? this.renderQueueService.run(item)
          : kind === 'reset'
            ? this.renderQueueService.reset(item)
            : this.renderQueueService.delete(item),
      ),
    ).subscribe({
      next: () => {
        this.selectedRows = [];
        this.refresh();
      },
      error: (e) => {
        this.loading.set(false);
        this.error.set(
          e?.message ? String(e.message) : this.i18n.t('card.file.error'),
        );
      },
    });
  }
}

import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  effect,
  inject,
  input,
  OnInit,
  output,
  signal,
} from '@angular/core';
import { ButtonModule } from 'primeng/button';
import { TranslocoPipe } from '@jsverse/transloco';
import { ProgressBarModule } from 'primeng/progressbar';
import { GameFilesService } from '../core/services/game-files.service';
import { gigabytes } from './game-files';
import { QueuedRow, UploadQueue, UploadQueues } from './upload-queue';

// What decides an upload lives with the queue: kept readable from here.
export { decide } from './upload-queue';
export type { Decision, UploadRow } from './upload-queue';

/** A duration in minutes and seconds: `53 min 12 s`. */
export function minutes(seconds: number): string {
  const whole = Math.round(seconds);
  return `${Math.floor(whole / 60)} min ${String(whole % 60).padStart(2, '0')} s`;
}

/** La part envoyee, en pourcents entiers. */
export function percent(row: { sent: number; file: { size: number } }): number {
  if (!row.file.size) return 0;
  return Math.floor((100 * row.sent) / row.file.size);
}

/**
 * Sends rushes into a tournament's `rushs` folder: they are chosen or
 * dropped, they go one by one, chunk by chunk (see `UploadQueue`). With
 * `queueKey`, the queue is the app's: the upload goes on, and is found again,
 * when the page changes. Each file received or reused is announced by
 * `uploaded`, with its name on the server; its copy to the final storage
 * goes on on the server side.
 */
@Component({
  selector: 'app-rush-upload',
  imports: [ButtonModule, ProgressBarModule, TranslocoPipe],
  template: `
    @if (picker()) {
      <div
        class="drop-zone"
        [class.dragging]="dragging()"
        (dragover)="onDragOver($event)"
        (dragleave)="dragging.set(false)"
        (drop)="onDrop($event)"
      >
        <span>{{ 'upload.dropHere' | transloco }}</span>
        <button
          pButton
          type="button"
          size="small"
          [outlined]="true"
          [disabled]="!tournamentUrl()"
          (click)="picker.click()"
        >
          {{ 'upload.chooseFiles' | transloco }}
        </button>
        <input
          #picker
          type="file"
          multiple
          accept="video/*,.mp4,.MP4,.mov,.MOV"
          hidden
          (change)="onPicked(picker)"
        />
      </div>
    }
    @if (rows().length) {
      <ul class="uploads">
        @for (row of rows(); track row.file) {
          <li [class.is-error]="row.state === 'error'">
            <span class="name" [title]="row.file.name">{{
              row.file.name
            }}</span>
            <span class="size">{{
              'files.gigabytes' | transloco: { value: gigabytes(row.file.size) }
            }}</span>
            <p-progressbar
              class="bar"
              [value]="percent(row)"
              [showValue]="row.state !== 'waiting'"
            />
            <span class="state">
              @switch (row.state) {
                @case ('waiting') {
                  {{ 'upload.waiting' | transloco }}
                }
                @case ('checking') {
                  {{ 'upload.checking' | transloco }}
                }
                @case ('sending') {
                  {{ 'upload.sending' | transloco }}
                }
                @case ('done') {
                  {{ 'upload.received' | transloco
                  }}{{ row.duration ? ' · ' + minutes(row.duration) : '' }} ·
                  {{ 'upload.copyingInBackground' | transloco }}
                }
                @case ('existing') {
                  {{
                    row.note?.key ?? 'upload.reusedInFolder'
                      | transloco: row.note?.params
                  }}
                }
                @case ('duplicate') {
                  {{ row.note?.key ?? '' | transloco: row.note?.params }}
                }
                @case ('error') {
                  {{
                    row.note
                      ? (row.note.key | transloco: row.note.params)
                      : row.error
                  }}
                }
              }
            </span>
            @if (row.state === 'duplicate') {
              <button
                pButton
                type="button"
                size="small"
                [text]="true"
                (click)="queue()?.sendAnyway(row)"
              >
                {{ 'upload.sendAnyway' | transloco }}
              </button>
            }
            @if (row.state === 'error') {
              <button
                pButton
                type="button"
                size="small"
                [text]="true"
                (click)="queue()?.retry(row)"
              >
                {{ 'upload.resume' | transloco }}
              </button>
            }
            @if (
              row.state !== 'done' &&
              row.state !== 'existing' &&
              row.state !== 'checking'
            ) {
              <button
                pButton
                type="button"
                size="small"
                severity="danger"
                [text]="true"
                (click)="queue()?.cancel(row)"
              >
                {{ 'common.cancel' | transloco }}
              </button>
            }
          </li>
        }
      </ul>
    }
  `,
  styles: `
    :host {
      display: flex;
      flex-direction: column;
      gap: 8px;
    }
    .drop-zone {
      display: flex;
      align-items: center;
      gap: 10px;
      padding: 12px;
      border: 2px dashed var(--border-strong);
      border-radius: 6px;
      color: var(--text-muted);
    }
    .drop-zone.dragging {
      border-color: var(--p-primary-color);
      background: var(--surface-2);
    }
    .uploads {
      list-style: none;
      margin: 0;
      padding: 0;
      display: flex;
      flex-direction: column;
      gap: 4px;
    }
    li {
      display: grid;
      grid-template-columns: minmax(8em, 1fr) 5em 10em auto auto auto;
      align-items: center;
      gap: 8px;
      font-size: var(--text-sm);
    }
    .name {
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .size {
      text-align: right;
      font-variant-numeric: tabular-nums;
    }
    .bar {
      height: 10px;
    }
    .is-error .state {
      color: var(--error);
    }
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class RushUploadComponent implements OnInit {
  /** The `self` link of the tournament receiving the rushes. */
  readonly tournamentUrl = input<string | null | undefined>(null);
  /**
   * The rush sub-folder to put the files in: that of a card sent before the
   * renaming. Empty: straight into `rushs/`.
   */
  readonly folder = input<string | null | undefined>(null);
  /** The name each file takes on the server, when it changes. */
  readonly names = input<Map<File, string> | null>(null);
  /** Show the area to choose or drop files. */
  readonly picker = input(true);
  /** Reuse a file of the same content already there under another name. */
  readonly reuseOtherNames = input(true);
  /** The app's queue to show (`card-12`); empty: a queue of its own. */
  readonly queueKey = input<string | null>(null);
  /** The server name of each file received or reused. */
  readonly uploaded = output<string>();

  readonly queue = signal<UploadQueue | null>(null);
  readonly dragging = signal(false);
  protected readonly gigabytes = gigabytes;
  protected readonly percent = percent;
  protected readonly minutes = minutes;

  private service = inject(GameFilesService);
  private queues = inject(UploadQueues);
  private destroyRef = inject(DestroyRef);

  constructor() {
    // The tournament or the setting may arrive after the queue.
    effect(() => {
      const queue = this.queue();
      if (queue) queue.settings = this.settings();
    });
  }

  ngOnInit(): void {
    const key = this.queueKey();
    const queue = key
      ? this.queues.get(key, this.settings())
      : new UploadQueue(this.settings(), this.service);
    this.queue.set(queue);
    const subscription = queue.uploaded.subscribe((name) =>
      this.uploaded.emit(name),
    );
    this.destroyRef.onDestroy(() => subscription.unsubscribe());
  }

  rows(): QueuedRow[] {
    return this.queue()?.rows() ?? [];
  }

  onDragOver(event: DragEvent): void {
    event.preventDefault();
    this.dragging.set(true);
  }

  onDrop(event: DragEvent): void {
    event.preventDefault();
    this.dragging.set(false);
    this.add(Array.from(event.dataTransfer?.files ?? []));
  }

  onPicked(picker: HTMLInputElement): void {
    this.add(Array.from(picker.files ?? []));
    picker.value = '';
  }

  /** Puts files into the queue; a file already in the queue does not go back in. */
  add(files: File[]): void {
    if (!this.tournamentUrl()) return;
    this.queue()?.add(files, (file) => this.target(file));
  }

  private settings() {
    return {
      tournamentUrl: this.tournamentUrl() ?? '',
      reuseOtherNames: this.reuseOtherNames(),
    };
  }

  /** The name of a file in the rushs folder: in the card's. */
  private target(file: File): string {
    const folder = this.folder();
    const name = this.names()?.get(file) ?? file.name;
    return folder ? `${folder}/${name}` : name;
  }
}

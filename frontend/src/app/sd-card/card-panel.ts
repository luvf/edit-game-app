import {
  ChangeDetectionStrategy,
  Component,
  computed,
  DestroyRef,
  effect,
  inject,
  input,
  output,
  signal,
  untracked,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { ButtonModule } from 'primeng/button';
import { CheckboxModule } from 'primeng/checkbox';
import { ProgressBarModule } from 'primeng/progressbar';
import { SelectModule } from 'primeng/select';
import { Subscription } from 'rxjs';
import { Card, CardService, CardTake } from '../core/services/card.service';
import { errorDetail } from '../core/services/game-files.service';
import { clock } from '../game-edit/game-segment';
import { gigabytes } from '../game-files/game-files';
import { QueuedRow, UploadQueues } from '../game-files/upload-queue';
import { CardFilesService } from './card-files';
import { TranslocoPipe } from '@jsverse/transloco';
import { I18nService, Msg } from '../core/i18n/i18n.service';
import { MsgPipe } from '../core/i18n/msg.pipe';

/** Where a file of a card stands, in words, and its colour. */
export interface FileState extends Msg {
  tone: 'ok' | 'busy' | 'todo' | 'warn' | 'error';
  /** La part envoyee, pendant l'envoi. */
  percent?: number;
}

/**
 * The state of a file of a card sent: what its upload queue says while it
 * handles it, otherwise what the server says.
 */
export function cardFileState(
  server: string | undefined,
  row: QueuedRow | undefined,
): FileState {
  if (server === 'in_place') return { key: 'card.file.inPlace', tone: 'ok' };
  if (
    row &&
    ['waiting', 'checking', 'sending', 'duplicate', 'error'].includes(row.state)
  ) {
    const percent = row.file.size
      ? Math.floor((100 * row.sent) / row.file.size)
      : 0;
    switch (row.state) {
      case 'waiting':
        return { key: 'card.file.queued', tone: 'busy' };
      case 'checking':
        return { key: 'upload.checking', tone: 'busy' };
      case 'sending':
        return {
          key: 'card.file.sending',
          params: { percent },
          tone: 'busy',
          percent,
        };
      case 'duplicate':
        return row.note
          ? { ...row.note, tone: 'warn' }
          : { key: 'card.file.elsewhere', tone: 'warn' };
      default:
        if (row.note) return { ...row.note, tone: 'error' };
        return row.error
          ? { key: '', text: row.error, tone: 'error' }
          : { key: 'card.file.error', tone: 'error' };
    }
  }
  switch (server) {
    case 'copying':
      return { key: 'card.file.copying', tone: 'busy' };
    case 'partial':
      return { key: 'card.file.partial', tone: 'todo' };
    case 'failed':
      return { key: 'card.file.copyFailed', tone: 'error' };
    default:
      return { key: 'card.file.toSend', tone: 'todo' };
  }
}

/**
 * A card of the tournament, takes and files as a tree, each with its state
 * on the server. Its files are sent from here: they must be on this PC
 * (chosen in this tab, or by choosing the card's folder again). The upload
 * goes on when the page changes; it resumes from here after a reload.
 */
@Component({
  selector: 'app-card-panel',
  imports: [
    FormsModule,
    RouterLink,
    ButtonModule,
    CheckboxModule,
    ProgressBarModule,
    SelectModule,
    TranslocoPipe,
    MsgPipe,
  ],
  templateUrl: './card-panel.html',
  styleUrl: './card-panel.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class CardPanelComponent {
  readonly card = input.required<Card>();
  readonly tournamentUrl = input.required<string>();
  /** What the analysis of a take says, per take (computed by the page). */
  readonly analysisLabels = input<Record<number, Msg | null>>({});
  /** The card changed on the server: the page reloads it. */
  readonly changed = output<void>();
  /** Relancer l'analyse : la page s'en charge. */
  readonly analyse = output<Card>();

  readonly expanded = signal(new Set<number>());
  /** The files checked for sending, by name on the server. */
  readonly selected = signal(new Set<string>());
  readonly deleting = signal(false);
  /** Also send the light copies, before the videos. */
  readonly withLrv = signal(true);
  readonly error = signal('');
  private touched = new Set<string>();

  /** The proxies a game of the card can get. */
  protected readonly proxyChoices = computed(() => [
    { value: 'low_lrv', label: this.i18n.t('card.proxyLowLrv') },
    { value: 'low', label: this.i18n.t('card.proxyLow') },
    { value: 'medium', label: this.i18n.t('card.proxyMedium') },
    { value: 'high', label: this.i18n.t('card.proxyHigh') },
    { value: '', label: this.i18n.t('card.noProxy') },
  ]);
  protected readonly clock = clock;
  protected readonly gigabytes = gigabytes;

  private i18n = inject(I18nService);
  private cardFiles = inject(CardFilesService);
  private queues = inject(UploadQueues);
  private cardService = inject(CardService);
  private subscription: Subscription | null = null;

  /** The card's upload queue, if it exists in this tab. */
  readonly queue = computed(() => this.queues.find(`card-${this.card().pk}`));

  constructor() {
    // Each file that arrives: the page reloads the card to see its state.
    effect(() => {
      const queue = this.queue();
      this.subscription?.unsubscribe();
      this.subscription =
        queue?.uploaded.subscribe(() => this.changed.emit()) ?? null;
    });
    inject(DestroyRef).onDestroy(() => this.subscription?.unsubscribe());
    // Check by default what is left to send, except choices made by hand.
    effect(() => {
      const defaults = this.allFiles().filter((name) => this.sendable(name));
      untracked(() => {
        const next = new Set(
          [...this.selected()].filter((name) => this.touched.has(name)),
        );
        for (const name of defaults) {
          if (!this.touched.has(name)) next.add(name);
        }
        this.selected.set(next);
      });
    });
  }

  readonly allFiles = computed(() =>
    this.card().takes.flatMap((take) => take.files),
  );

  /** The file on this PC of a card's file. */
  local(name: string): File | null {
    const card = this.card();
    return this.cardFiles.file(card.pk, card.folder, name);
  }

  state(name: string): FileState {
    const row = this.queue()
      ?.rows()
      .find((r) => r.target === name);
    return cardFileState(this.card().progress.files[name], row);
  }

  /** A file that can go: on this PC, and not on the server yet. */
  sendable(name: string): boolean {
    const tone = this.state(name).tone;
    return (
      !!this.local(name) &&
      (tone === 'todo' || tone === 'warn' || tone === 'error')
    );
  }

  /** The files of the card not on the server yet. */
  readonly missing = computed(
    () =>
      this.allFiles().filter((name) => this.state(name).tone !== 'ok').length,
  );
  /** The missing files that are not on this PC either. */
  readonly notHere = computed(
    () =>
      this.allFiles().filter(
        (name) => this.state(name).tone !== 'ok' && !this.local(name),
      ).length,
  );
  readonly toSend = computed(
    () => this.allFiles().filter((name) => this.selected().has(name)).length,
  );

  toggleTake(take: CardTake): void {
    this.expanded.update((open) => {
      const next = new Set(open);
      if (next.has(take.pk)) next.delete(take.pk);
      else next.add(take.pk);
      return next;
    });
  }

  select(names: string[], on: boolean): void {
    this.selected.update((all) => {
      const next = new Set(all);
      for (const name of names) {
        if (!this.sendable(name)) continue;
        this.touched.add(name);
        if (on) next.add(name);
        else next.delete(name);
      }
      return next;
    });
  }

  allSelected(names: string[]): boolean {
    const choosable = names.filter((name) => this.sendable(name));
    return (
      !!choosable.length && choosable.every((name) => this.selected().has(name))
    );
  }

  /** The share of a take sent while files are going; null otherwise. */
  takeProgress(take: CardTake): number | null {
    let size = 0;
    let sent = 0;
    let busy = false;
    for (const name of take.files) {
      const file = this.local(name);
      const row = this.queue()
        ?.rows()
        .find((r) => r.target === name);
      const weight = file?.size ?? row?.file.size ?? 0;
      const state = this.state(name);
      size += weight;
      if (state.tone === 'ok') sent += weight;
      else if (row) sent += row.sent;
      busy ||= state.tone === 'busy';
    }
    return busy && size ? Math.floor((100 * sent) / size) : null;
  }

  takeSummary(take: CardTake): string {
    const ok = take.files.filter((name) => this.state(name).tone === 'ok');
    return this.i18n.t('card.onServer', {
      done: ok.length,
      total: take.files.length,
    });
  }

  /** The light copy of a card's file, by its name on the server. */
  lightOf(name: string): string {
    for (const take of this.card().takes) {
      const i = take.files.indexOf(name);
      if (i >= 0) return take.lrv_files?.[i] ?? '';
    }
    return '';
  }

  /** A light copy that can go: on this PC, not on the server yet. */
  lightSendable(name: string): boolean {
    return !!name && this.sendable(name);
  }

  /** The card's files chosen on this PC: those missing go. */
  onPicked(picker: HTMLInputElement): void {
    const files = Array.from(picker.files ?? []);
    picker.value = '';
    if (!files.length) return;
    this.cardFiles.keep(this.card().pk, files);
    if (!this.notHere()) this.error.set('');
    else
      this.error.set(
        this.i18n.t('card.notInFolder', { count: this.notHere() }),
      );
  }

  /** Sends the checked files, under their name on the server. */
  send(): void {
    const card = this.card();
    const videos = this.allFiles().filter(
      (name) => this.selected().has(name) && this.sendable(name),
    );
    // The light copies first: the `low_lrv` proxy is made as soon as they
    // arrive, without waiting for the videos.
    const lights = this.withLrv()
      ? videos
          .map((name) => this.lightOf(name))
          .filter((name) => this.lightSendable(name))
      : [];
    const files = [...lights, ...videos]
      .map((name) => [name, this.local(name)] as const)
      .filter((pair): pair is readonly [string, File] => !!pair[1]);
    const names = new Map(files.map(([name, file]) => [file, name]));
    const queue = this.queues.get(`card-${card.pk}`, {
      tournamentUrl: this.tournamentUrl(),
      reuseOtherNames: false,
    });
    // Checked then sent: they go even if their content is already
    // elsewhere; the server always refuses to overwrite a file in place.
    queue.add(
      files.map(([, file]) => file),
      (file) => names.get(file) ?? file.name,
      true,
    );
    for (const [name] of files) this.touched.add(name);
    this.selected.set(new Set());
  }

  /** The proxy of the card's games, when they are created or their rushes arrive. */
  setProxy(preset: Card['proxy_preset']): void {
    this.cardService.update(this.card(), { proxy_preset: preset }).subscribe({
      next: () => this.changed.emit(),
      error: (error) => this.error.set(errorDetail(error)),
    });
  }

  /** Forgets the card; its files and games stay. */
  remove(): void {
    if (!this.deleting()) {
      this.deleting.set(true);
      return;
    }
    this.deleting.set(false);
    this.cardService.delete(this.card()).subscribe({
      next: () => this.changed.emit(),
      error: (error) => this.error.set(errorDetail(error)),
    });
  }

  /** Where the card's files go, in words. */
  where(): string {
    const card = this.card();
    if (!card.folder) return 'rushs/';
    return card.renamed ? `rushs/${card.folder}_…` : `rushs/${card.folder}/`;
  }
}

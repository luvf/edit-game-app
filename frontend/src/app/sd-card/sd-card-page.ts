import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  OnDestroy,
  OnInit,
  signal,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute } from '@angular/router';
import { ButtonModule } from 'primeng/button';
import { CheckboxModule } from 'primeng/checkbox';
import { InputNumberModule } from 'primeng/inputnumber';
import { ProgressBarModule } from 'primeng/progressbar';
import { InputTextModule } from 'primeng/inputtext';
import { SelectModule } from 'primeng/select';
import { Tournament } from '../core/models/models';
import { firstValueFrom } from 'rxjs';
import {
  Card,
  CardService,
  CardTake,
  SplitPreview,
  SplitPreviewService,
} from '../core/services/card.service';
import {
  errorDetail,
  GameFilesService,
} from '../core/services/game-files.service';
import { NavService } from '../core/services/nav.service';
import { TournamentService } from '../core/services/tournament.service';
import { clock } from '../game-edit/game-segment';
import { gigabytes } from '../game-files/game-files';
import { UploadQueues } from '../game-files/upload-queue';
import {
  CardFile,
  dayNumber,
  groupTakes,
  isCameraVideo,
  lrvName,
  suggestedOffset,
  Take,
} from './card-plan';
import { CardFilesService, localName } from './card-files';
import { CardPanelComponent } from './card-panel';
import { DiskImportComponent } from './disk-import';
import { readMp4Info } from './mp4-index';
import { METHOD_NAMES, ReadMethod, sampleTake } from './take-sampler';
import { TranslocoPipe } from '@jsverse/transloco';
import { I18nService, Msg, rawMsg } from '../core/i18n/i18n.service';
import { MsgPipe } from '../core/i18n/msg.pipe';

/** A take as the page shows it: its day and its field. */
interface TakeRow {
  take: Take;
  day: number;
  field: number;
}

/** Where a take's preview stands: its frames read, then its games. */
export interface PreviewState {
  id: string | null;
  phase: 'queued' | 'reading' | 'analysing' | 'done' | 'failed';
  done: number;
  total: number;
  proposals: SplitPreview['proposals'];
  error: string;
  /** How the frames are read: WebCodecs, or the player, slower. */
  method?: ReadMethod;
}

/** What a take's preview says, in words. */
export function previewLabel(state: PreviewState | undefined): Msg | null {
  if (!state) return null;
  switch (state.phase) {
    case 'queued':
      return { key: 'sdCard.preview.queued' };
    case 'reading': {
      const percent = Math.floor((100 * state.done) / (state.total || 1));
      return state.method
        ? {
            key: 'sdCard.preview.readingWith',
            params: { percent, method: { key: METHOD_NAMES[state.method] } },
          }
        : { key: 'sdCard.preview.reading', params: { percent } };
    }
    case 'analysing':
      return state.total
        ? {
            key: 'sdCard.analysis.percent',
            params: { percent: Math.floor((100 * state.done) / state.total) },
          }
        : { key: 'sdCard.analysis.queued' };
    case 'done':
      return state.proposals.length
        ? {
            key: 'sdCard.analysis.proposed',
            params: { count: state.proposals.length },
          }
        : { key: 'sdCard.analysis.none' };
    default:
      return { key: 'sdCard.preview.failed', params: { error: state.error } };
  }
}

/**
 * The files of a card not on the server yet, found among those chosen on
 * the PC by their original name, with their name when sent; and how many
 * are missing from the chosen folder.
 */
export function resumeNames(
  card: Pick<Card, 'folder' | 'takes' | 'progress'>,
  files: File[],
  withLrv = true,
): { names: Map<File, string>; absent: number } {
  const byName = new Map(files.map((f) => [f.name.toUpperCase(), f]));
  const names = new Map<File, string>();
  let absent = 0;
  // The light copies first, when the PC has them: the low (.LRV) proxy is
  // made as soon as they arrive. A missing copy is not missing.
  if (withLrv) {
    for (const name of card.takes.flatMap((take) => take.lrv_files ?? [])) {
      const state = card.progress.files[name];
      if (!name || state === 'in_place' || state === 'copying') continue;
      const file = byName.get(localName(name, card.folder).toUpperCase());
      if (file) names.set(file, name.split('/').pop() ?? name);
    }
  }
  for (const name of card.takes.flatMap((take) => take.files)) {
    // In place, or received whole and being copied: nothing to send again.
    const state = card.progress.files[name];
    if (state === 'in_place' || state === 'copying') continue;
    const file = byName.get(localName(name, card.folder).toUpperCase());
    if (!file) {
      absent += 1;
      continue;
    }
    // The upload panel adds the sub-folder of an old card itself.
    names.set(file, name.split('/').pop() ?? name);
  }
  return { names, absent };
}

/** Where a card's files go, in words. */
export function whereFiles(
  card: { folder: string; renamed: boolean },
  file = '<file>',
): string {
  if (!card.folder) return `rushs/${file}`;
  return card.renamed
    ? `rushs/${card.folder}_${file}`
    : `rushs/${card.folder}/${file}`;
}

/** The name of a file renamed after its card: `<card>_<name>`. */
export function renamed(folder: string, name: string): string {
  return `${folder}_${name}`;
}

/** What the analysis of a take says, in words. */
export function analysisLabel(take: CardTake): Msg {
  const analysis = take.analysis;
  if (!analysis) return { key: 'sdCard.analysis.waitingFiles' };
  switch (analysis.status) {
    case 'waiting':
      return { key: 'sdCard.analysis.queued' };
    case 'running':
      return analysis.total
        ? {
            key: 'sdCard.analysis.percentOn',
            params: {
              percent: Math.floor((100 * analysis.done) / analysis.total),
              device: analysis.device,
            },
          }
        : { key: 'sdCard.analysis.running' };
    case 'done':
      return take.proposals.length
        ? {
            key: 'sdCard.analysis.proposed',
            params: { count: take.proposals.length },
          }
        : { key: 'sdCard.analysis.none' };
    default:
      return {
        key: 'sdCard.analysis.failed',
        params: { error: analysis.error },
      };
  }
}

/** A card still has something going on: files on their way or analysis. */
export function cardBusy(card: Card): boolean {
  return (
    card.progress.counts['copying'] > 0 ||
    card.takes.some(
      (take) =>
        take.analysis?.status === 'waiting' ||
        take.analysis?.status === 'running',
    )
  );
}

/** The folder a card will get, as the server makes it from its name. */
export function folderOf(name: string): string {
  return name
    .trim()
    .replace(/\s+/g, '_')
    .normalize('NFKD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .replace(/[^\w\s-]/g, '')
    .replace(/[-\s]+/g, '-')
    .replace(/^[-_]+|[-_]+$/g, '')
    .slice(0, 70);
}

/** What the server already knows of a card's file, before it is sent. */
export type Presence =
  | 'checking'
  | 'absent'
  | 'partial'
  | 'here'
  | 'conflict'
  | 'same-content'
  | 'elsewhere';

/** Where a file stands, in words, from its upload queue or the server. */
export function fileStateLabel(
  presence: Presence | undefined,
  row:
    | {
        state: string;
        sent: number;
        file: { size: number };
        error: string;
        note?: Msg | null;
      }
    | undefined,
  inPlace: boolean,
): Msg & {
  tone: 'ok' | 'busy' | 'todo' | 'warn' | 'error';
  /** La part envoyee, pendant l'envoi. */
  percent?: number;
} {
  if (inPlace) return { key: 'card.file.inPlace', tone: 'ok' };
  if (row) {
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
      case 'done':
        return { key: 'card.file.copying', tone: 'busy' };
      case 'existing':
        return { ...(row.note ?? { key: 'sdCard.file.onServer' }), tone: 'ok' };
      case 'duplicate':
        return {
          ...(row.note ?? { key: 'sdCard.file.elsewhere' }),
          tone: 'warn',
        };
      default:
        return {
          ...(row.note ??
            (row.error ? rawMsg(row.error) : { key: 'card.file.error' })),
          tone: 'error',
        };
    }
  }
  switch (presence) {
    case 'checking':
      return { key: 'upload.checking', tone: 'busy' };
    case 'partial':
      return { key: 'card.file.partial', tone: 'todo' };
    case 'here':
      return { key: 'sdCard.file.onServer', tone: 'ok' };
    case 'conflict':
      return { key: 'sdCard.file.conflict', tone: 'error' };
    case 'same-content':
      return { key: 'sdCard.file.sameContent', tone: 'warn' };
    case 'elsewhere':
      return { key: 'sdCard.file.otherTournament', tone: 'warn' };
    default:
      return { key: 'card.file.toSend', tone: 'todo' };
  }
}

/** L'heure de la camera, telle qu'elle l'a ecrite : `AAAA-MM-JJ HH:MM`. */
export function cameraClock(date: Date | null): string {
  return date ? date.toISOString().slice(0, 16).replace('T', ' ') : '—';
}

/**
 * Unload a whole SD card into a tournament: its folder is chosen, the page
 * reads the index of each video (without reading the frames), sorts the
 * chapters into takes and the takes into tournament days, then sends
 * everything into a folder of the card, `rushs/<card>/`.
 */
@Component({
  selector: 'app-sd-card-page',
  imports: [
    FormsModule,
    ButtonModule,
    CheckboxModule,
    InputNumberModule,
    ProgressBarModule,
    InputTextModule,
    SelectModule,
    CardPanelComponent,
    DiskImportComponent,
    TranslocoPipe,
    MsgPipe,
  ],
  templateUrl: './sd-card-page.html',
  styleUrl: './sd-card-page.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SdCardPageComponent implements OnInit, OnDestroy {
  readonly tournament = signal<Tournament | null>(null);
  readonly cards = signal<Card[]>([]);
  /** Where the reading of the chosen card's indexes stands. */
  readonly reading = signal<{ done: number; total: number } | null>(null);
  readonly takes = signal<Take[]>([]);
  readonly skipped = signal(0);

  readonly name = signal('');
  /** The field of the whole card; each take may change it. */
  readonly field = signal(1);
  /** The fields and days changed by hand, per take. */
  readonly takeFields = signal<Record<string, number>>({});
  readonly takeDays = signal<Record<string, number>>({});
  /** How to read the takes' frames: the `.LRV`, or the server. */
  readonly readMethod = signal<ReadMethod>('lrv');
  /** Also send the light copies (`.LRV`), before the videos. */
  readonly withLrv = signal(true);
  protected readonly readMethods = computed(() =>
    (['lrv', 'lrv-server', 'index'] as ReadMethod[]).map((value) => ({
      value,
      label: this.i18n.t(METHOD_NAMES[value]),
    })),
  );
  /** The preview of each take, read as soon as the card is chosen. */
  readonly previews = signal<Partial<Record<string, PreviewState>>>({});

  readonly sending = signal(false);
  readonly sentCard = signal<Card | null>(null);
  /** The takes opened in the table: their files are visible. */
  readonly expanded = signal(new Set<string>());
  /** The files checked for sending. */
  readonly selected = signal(new Set<File>());
  /** The files checked or unchecked by hand: their choice holds. */
  private touched = new Set<File>();
  /** What the server already knows of each file, before it is sent. */
  readonly presence = signal(new Map<File, Presence>());
  private presenceRound = 0;
  /** The card whose upload is resumed, while its folder is chosen. */
  private resuming: Card | null = null;
  readonly message = signal<{ text: string; error: boolean } | null>(null);

  protected readonly gigabytes = gigabytes;
  protected readonly clock = clock;
  protected readonly cameraClock = cameraClock;
  protected readonly analysisLabel = analysisLabel;
  protected readonly folderOf = folderOf;
  protected readonly whereFiles = whereFiles;
  protected readonly previewLabel = previewLabel;
  /** Each card choice restarts the previews: the old ones stop. */
  private generation = 0;
  private refresh: ReturnType<typeof setInterval> | null = null;

  /**
   * The name of each file in the card's folder, once the card is recorded:
   * renamed with its prefix, which the server chose.
   */
  readonly names = computed(() => {
    const card = this.sentCard();
    const folder = card?.folder ?? folderOf(this.name());
    // The files keep their name, in the card's folder; a few cards sent on
    // 25 November 2026 renamed them with its prefix.
    const rename = card ? card.renamed : false;
    return new Map(
      this.takes().flatMap((take) =>
        take.files.map((f): [File, string] => [
          f.file,
          rename ? renamed(folder, f.file.name) : f.file.name,
        ]),
      ),
    );
  });

  readonly tournamentUrl = computed(
    () => this.tournament()?._links?.self?.href ?? '',
  );
  /**
   * The offset of the camera clock, in seconds: zero when it falls within
   * the tournament; otherwise whole days, which put the first take on day 1
   * and keep the gap between the takes. It does not touch the files, only
   * the days.
   */
  readonly offset = computed(
    () => suggestedOffset(this.takes(), this.tournament()?.date ?? '') ?? 0,
  );
  readonly rows = computed((): TakeRow[] =>
    this.takes().map((take) => ({
      take,
      // A take without a date falls on the first day; it is fixed by hand.
      day:
        this.takeDays()[take.take] ??
        Math.max(
          dayNumber(
            take.recordedAt,
            this.offset(),
            this.tournament()?.date ?? '',
          ),
          1,
        ),
      field: this.takeFields()[take.take] ?? this.field(),
    })),
  );
  readonly totals = computed(() => {
    const takes = this.takes();
    return {
      files: takes.reduce((n, t) => n + t.files.length, 0),
      size: takes.reduce((n, t) => n + t.size, 0),
      duration: takes.reduce((n, t) => n + t.duration, 0),
    };
  });
  readonly canSend = computed(
    () => !!this.takes().length && !this.sending() && !this.sentCard(),
  );

  /** The chapters of a take of the chosen card, for their hover. */
  pickedChapters(take: Take): string {
    return this.chapters(
      take.files.map((f) => ({
        name: f.file.name,
        duration: f.info.duration,
      })),
    );
  }

  /** The chapters of a take sent, for their hover. */
  chapterList(take: CardTake): string {
    return this.chapters(
      take.files.map((name, i) => ({
        name: name.split('/').pop() ?? name,
        duration: take.durations[i] ?? null,
      })),
    );
  }

  /** The chapters of a take, for their hover: name and duration of each. */
  chapters(files: { name: string; duration: number | null }[]): string {
    return files
      .map((f) => `${f.name}${f.duration ? ` · ${clock(f.duration)}` : ''}`)
      .join('\n');
  }

  private route = inject(ActivatedRoute);
  private i18n = inject(I18nService);
  private tournamentService = inject(TournamentService);
  private cardService = inject(CardService);
  private previewService = inject(SplitPreviewService);
  private cardFiles = inject(CardFilesService);
  private queues = inject(UploadQueues);
  private filesService = inject(GameFilesService);
  /** All the files of the chosen folder: the validation reads them here. */
  private picked: File[] = [];
  private navService = inject(NavService);

  ngOnInit(): void {
    this.route.queryParamMap.subscribe((params) => {
      const url = params.get('url');
      if (!url) return;
      this.tournamentService.get(url).subscribe({
        next: (tournament) => {
          if (!tournament) return;
          this.tournament.set(tournament);
          this.navService.setTournament(tournament.name, url, true);
          this.loadCards();
        },
        error: (error) => this.say(errorDetail(error), true),
      });
    });
  }

  ngOnDestroy(): void {
    this.navService.clear();
    // The running previews stop with the page.
    this.generation++;
    if (this.refresh) clearInterval(this.refresh);
  }

  /** The card whose deletion is being confirmed. */
  readonly deleting = signal<number | null>(null);

  /**
   * Forgets a card, its takes and its proposals. Its files stay in the rush
   * folder, and the games already created stay.
   */
  deleteCard(card: Card): void {
    if (this.deleting() !== card.pk) {
      this.deleting.set(card.pk);
      return;
    }
    this.deleting.set(null);
    this.cardService.delete(card).subscribe({
      next: () => {
        if (this.sentCard()?.pk === card.pk) this.sentCard.set(null);
        this.say(this.i18n.t('sdCard.cardDeleted', { name: card.name }));
        this.loadCards();
      },
      error: (error) => this.say(errorDetail(error), true),
    });
  }

  /** The files of a card not on the server yet. */
  missingFiles(card: Card): number {
    const counts = card.progress.counts;
    return counts['to_send'] + counts['partial'] + counts['failed'];
  }

  /** Resumes a card's upload: its folder is chosen again on the PC. */
  resume(card: Card, picker: HTMLInputElement): void {
    this.resuming = card;
    picker.click();
  }

  /**
   * Finds in the chosen folder the card's files not on the server yet, by
   * their original name, and sends them under their name.
   */
  onResumePicked(picker: HTMLInputElement): void {
    const card = this.resuming;
    const files = Array.from(picker.files ?? []);
    picker.value = '';
    this.resuming = null;
    if (!card || !files.length) return;
    this.cardFiles.keep(card.pk, files);
    const { names, absent } = resumeNames(card, files, this.withLrv());
    if (!names.size) {
      this.say(
        absent
          ? this.i18n.t('sdCard.resumeNoneHere', { absent, name: card.name })
          : this.i18n.t('sdCard.resumeAllThere', { name: card.name }),
        !!absent,
      );
      return;
    }
    this.takes.set([]);
    this.sentCard.set(card);
    // A file already in the card's queue does not go in twice.
    const queue = this.queueOf(card);
    const fresh = [...names.keys()].filter(
      (file) => !queue.has(this.targetOf(card, names, file)),
    );
    this.say(
      this.i18n.t('sdCard.resuming', { name: card.name, count: fresh.length }) +
        (names.size > fresh.length
          ? this.i18n.t('sdCard.resumingInProgress', {
              count: names.size - fresh.length,
            })
          : '') +
        (absent
          ? this.i18n.t('sdCard.resumingMissing', { count: absent })
          : '.'),
      !!absent,
    );
    queue.add(fresh, (file) => this.targetOf(card, names, file));
  }

  toggleTake(take: string): void {
    this.expanded.update((open) => {
      const next = new Set(open);
      if (next.has(take)) next.delete(take);
      else next.add(take);
      return next;
    });
  }

  /** The name a chosen file has, or will have, in the rush folder. */
  pickedTarget(file: File): string {
    const card = this.sentCard();
    if (card) return this.targetOf(card, this.names(), file);
    const folder = folderOf(this.name());
    return folder ? `${folder}/${file.name}` : file.name;
  }

  /** Where a chosen file stands: its upload queue, otherwise the server. */
  fileState(file: File) {
    const card = this.sentCard();
    const target = this.pickedTarget(file);
    const queue = card ? this.queues.find(`card-${card.pk}`) : undefined;
    const row = queue?.rows().find((r) => r.target === target);
    const sent = card && this.cards().find((c) => c.pk === card.pk);
    const inPlace = sent ? sent.progress.files[target] === 'in_place' : false;
    return fileStateLabel(this.presence().get(file), row, inPlace);
  }

  /**
   * The share of a take sent, while files are going; null otherwise. A file
   * already on the server counts as sent.
   */
  takeProgress(take: Take): number | null {
    const card = this.sentCard();
    const queue = card ? this.queues.find(`card-${card.pk}`) : undefined;
    if (!queue) return null;
    let size = 0;
    let sent = 0;
    let busy = false;
    for (const { file } of take.files) {
      const target = this.pickedTarget(file);
      const row = queue.rows().find((r) => r.target === target);
      size += file.size;
      if (this.fileState(file).tone === 'ok') sent += file.size;
      else if (row) sent += row.sent;
      busy ||= this.fileState(file).tone === 'busy';
    }
    return busy && size ? Math.floor((100 * sent) / size) : null;
  }

  /** The files of a take in place, for the take's row. */
  takeSummary(take: Take): string {
    const states = take.files.map((f) => this.fileState(f.file).tone);
    const ok = states.filter((tone) => tone === 'ok').length;
    const errors = states.filter((tone) => tone === 'error').length;
    return (
      this.i18n.t('card.onServer', { done: ok, total: states.length }) +
      (errors ? this.i18n.t('sdCard.withErrors', { count: errors }) : '')
    );
  }

  /**
   * Asks the server what it already has of each chosen file, under the name
   * it would have there: already there, another file of that name, the same
   * content elsewhere. Reads 2 MB of each file.
   */
  async checkPresence(): Promise<void> {
    const round = ++this.presenceRound;
    const url = this.tournamentUrl();
    const files = this.takes().flatMap((take) => take.files.map((f) => f.file));
    if (!url || !files.length) return;
    this.presence.set(new Map(files.map((f) => [f, 'checking' as Presence])));
    for (const file of files) {
      if (round !== this.presenceRound) return;
      let state: Presence = 'absent';
      try {
        const found = await this.filesService.lookup(
          url,
          this.pickedTarget(file),
          await this.filesService.quickFingerprint(file),
        );
        const same = found?.same_name;
        if (same?.status === 'partial') state = 'partial';
        else if (same)
          state = same.same_content === false ? 'conflict' : 'here';
        else if (found?.matches.some((m) => m.same_tournament))
          state = 'same-content';
        else if (found?.matches.length) state = 'elsewhere';
      } catch {
        state = 'absent';
      }
      if (round !== this.presenceRound) return;
      this.presence.update((all) => new Map(all).set(file, state));
      // Check by default what is to send, except choices made by hand.
      if (!this.touched.has(file)) this.setSelected(file, this.sendable(file));
    }
  }

  /**
   * A file that can be checked: not already in place under its name, and
   * not in conflict with another file of that name (the server does not
   * overwrite it).
   */
  sendable(file: File): boolean {
    const presence = this.presence().get(file);
    const state = this.fileState(file);
    return (
      state.tone !== 'ok' &&
      state.tone !== 'busy' &&
      presence !== 'here' &&
      presence !== 'conflict'
    );
  }

  private setSelected(file: File, on: boolean): void {
    this.selected.update((all) => {
      const next = new Set(all);
      if (on) next.add(file);
      else next.delete(file);
      return next;
    });
  }

  /** Checks or unchecks a file, or several (a take, the card). */
  select(files: File[], on: boolean): void {
    for (const file of files) {
      if (!this.sendable(file)) continue;
      this.touched.add(file);
      this.setSelected(file, on);
    }
  }

  /** The checkable files of a list are all checked. */
  allSelected(files: File[]): boolean {
    const choosable = files.filter((f) => this.sendable(f));
    return !!choosable.length && choosable.every((f) => this.selected().has(f));
  }

  /** The files of the chosen card. */
  readonly pickedFiles = computed(() =>
    this.takes().flatMap((take) => take.files.map((f) => f.file)),
  );
  takeFiles(take: Take): File[] {
    return take.files.map((f) => f.file);
  }
  /** Combien de fichiers coches partiront. */
  readonly toSend = computed(
    () => this.pickedFiles().filter((f) => this.selected().has(f)).length,
  );

  setName(name: string): void {
    this.name.set(name);
    // The name changes the folder: ask again, once the typing is done.
    clearTimeout(this.nameTimer);
    this.nameTimer = setTimeout(() => void this.checkPresence(), 700);
  }
  private nameTimer: ReturnType<typeof setTimeout> | undefined;

  /**
   * Sends the checked files: the card is recorded if it is not yet.
   */
  sendAll(): void {
    const card = this.sentCard();
    if (!card) {
      this.send();
      return;
    }
    this.queueSelected(card);
  }

  /**
   * Queues the checked files. Those whose content is already elsewhere go
   * without asking again: they were checked for that.
   */
  private queueSelected(card: Card): void {
    const names = this.names();
    const files = this.pickedFiles().filter(
      (file) => this.selected().has(file) && this.sendable(file),
    );
    const known = (file: File) => {
      const presence = this.presence().get(file);
      return presence === 'same-content' || presence === 'elsewhere';
    };
    const targetOf = (file: File) => this.targetOf(card, names, file);
    const queue = this.queueOf(card);
    // The light copies of the checked videos go first: a game's low (.LRV)
    // proxy is made as soon as they arrive.
    if (this.withLrv()) {
      const chosen = new Set(files);
      const lights = this.takes()
        .flatMap((take) => take.files)
        .filter((f) => chosen.has(f.file) && f.lrv)
        .map((f) => f.lrv as File)
        .filter((lrv) => {
          const state = card.progress?.files[targetOf(lrv)];
          return state !== 'in_place' && state !== 'copying';
        });
      queue.add(lights, targetOf, true);
    }
    queue.add(
      files.filter((f) => !known(f)),
      targetOf,
    );
    queue.add(files.filter(known), targetOf, true);
    this.selected.set(new Set());
  }

  /** A card's upload queue: it lives as long as the tab. */
  queueOf(card: Card) {
    return this.queues.get(`card-${card.pk}`, {
      tournamentUrl: this.tournamentUrl(),
      reuseOtherNames: false,
    });
  }

  /** The name of a card's file in the rush folder. */
  private targetOf(card: Card, names: Map<File, string>, file: File): string {
    const name = names.get(file) ?? file.name;
    return card.renamed || !card.folder ? name : `${card.folder}/${name}`;
  }

  /** The cards uploading, except the table's: it shows its own. */
  readonly otherUploads = computed(() =>
    this.uploadingCards().filter(
      (card) => !this.takes().length || card.pk !== this.sentCard()?.pk,
    ),
  );

  /** The cards with files in an upload queue, plus the one sent. */
  readonly uploadingCards = computed(() => {
    const sent = this.sentCard();
    const cards = this.cards().filter(
      (card) => this.queues.find(`card-${card.pk}`)?.rows().length,
    );
    return sent && !cards.some((c) => c.pk === sent.pk)
      ? [sent, ...cards]
      : cards;
  });

  /** Relance l'analyse des prises completes d'une carte. */
  /** Reading again from the PC the takes of a card already sent, per take. */
  readonly reanalysis = signal<Partial<Record<number, PreviewState>>>({});
  /** The card whose takes are read again, while its folder is chosen. */
  private analysing: Card | null = null;

  /** What the analysis of each take of a card says, reading again included. */
  labelsOf(card: Card): Record<number, Msg | null> {
    const again = this.reanalysis();
    return Object.fromEntries(
      card.takes.map((take) => [
        take.pk,
        again[take.pk] ? previewLabel(again[take.pk]) : analysisLabel(take),
      ]),
    );
  }

  /** The takes of a card whose files are not all on the server. */
  takesWithoutFiles(card: Card): CardTake[] {
    return card.takes.filter((take) =>
      take.files.some((name) => card.progress.files[name] !== 'in_place'),
    );
  }

  /**
   * Runs a card's analysis again: on the server for the takes whose files
   * it has; from the PC for the others, whose folder is chosen again.
   */
  reanalyse(card: Card, picker: HTMLInputElement): void {
    const missing = this.takesWithoutFiles(card);
    if (missing.length) {
      // The folder choice must start from the click itself.
      this.analysing = card;
      picker.click();
    }
    this.cardService.analyse(card).subscribe({
      next: (result) => {
        this.say(
          this.i18n.t('sdCard.reanalysed', { count: result.queued }) +
            (missing.length
              ? this.i18n.t('sdCard.reanalysedFromPc', {
                  count: missing.length,
                })
              : '.'),
        );
        this.loadCards();
      },
      error: (error) => this.say(errorDetail(error), true),
    });
  }

  /** Reads again from the PC the frames of the takes without files on the server. */
  async onAnalysePicked(picker: HTMLInputElement): Promise<void> {
    const card = this.analysing;
    const files = Array.from(picker.files ?? []);
    picker.value = '';
    this.analysing = null;
    if (!card || !files.length) return;
    this.cardFiles.keep(card.pk, files);
    const byName = new Map(files.map((f) => [f.name.toUpperCase(), f]));
    for (const take of this.takesWithoutFiles(card)) {
      const set = (change: Partial<PreviewState>) =>
        this.reanalysis.update((all) => ({
          ...all,
          [take.pk]: {
            ...({
              id: null,
              phase: 'queued',
              done: 0,
              total: 0,
              proposals: [],
              error: '',
            } as PreviewState),
            ...all[take.pk],
            ...change,
          },
        }));
      try {
        const chapters: CardFile[] = [];
        for (const name of take.files) {
          const original = localName(name, card.folder).toUpperCase();
          const file = byName.get(original);
          if (!file)
            throw new Error(
              this.i18n.t('sdCard.notInFolder', { name: original }),
            );
          chapters.push({
            file,
            info: await readMp4Info(file),
            lrv: byName.get(lrvName(original)) ?? null,
          });
        }
        const id = await this.previewOf(chapters, set, () => false);
        if (!id) continue;
        await firstValueFrom(this.previewService.attach(id, take.pk));
        void this.follow(id, (change) => {
          set(change);
          if (change.phase === 'done') this.loadCards();
        });
      } catch (error) {
        set({ phase: 'failed', error: errorDetail(error) });
      }
    }
  }

  /** Reads the index of each video of the chosen folder, then sorts the takes. */
  async onPicked(input: HTMLInputElement): Promise<void> {
    const all = Array.from(input.files ?? []);
    input.value = '';
    this.picked = all;
    const videos = all.filter((file) => isCameraVideo(file.name));
    this.skipped.set(all.length - videos.length);
    this.sentCard.set(null);
    this.message.set(null);
    this.reading.set({ done: 0, total: videos.length });
    // The .LRV read the frames here, and go before the videos (proxy).
    const lrvs = new Map(
      all
        .filter((file) => /\.lrv$/i.test(file.name))
        .map((file) => [file.name.toUpperCase(), file]),
    );
    const files: CardFile[] = [];
    for (const file of videos) {
      files.push({
        file,
        info: await readMp4Info(file),
        lrv: lrvs.get(lrvName(file.name)) ?? null,
      });
      this.reading.set({ done: files.length, total: videos.length });
    }
    this.reading.set(null);
    const takes = groupTakes(files);
    this.takes.set(takes);
    this.takeFields.set({});
    this.takeDays.set({});
    // A new card, a new name: not that of the card before.
    // No default name: without a name, the files go into rushs/.
    this.name.set('');
    this.expanded.set(new Set());
    this.selected.set(new Set());
    this.touched = new Set();
    void this.checkPresence();
    void this.preview(takes);
  }

  /**
   * Reads the frames of each take, one after the other, and asks the server
   * for its games: nothing is created, the card does not exist yet.
   */
  private async preview(takes: Take[]): Promise<void> {
    const generation = ++this.generation;
    const stale = () => generation !== this.generation;
    this.previews.set(
      Object.fromEntries(
        takes.map((take) => [
          take.take,
          {
            id: null,
            phase: 'queued',
            done: 0,
            total: 0,
            proposals: [],
            error: '',
          } as PreviewState,
        ]),
      ),
    );
    for (const take of takes) {
      if (stale()) return;
      const set = (change: Partial<PreviewState>) =>
        !stale() &&
        this.previews.update((all) => ({
          ...all,
          [take.take]: { ...(all[take.take] as PreviewState), ...change },
        }));
      try {
        const id = await this.previewOf(take.files, set, stale);
        if (!id) return;
        void this.follow(id, set);
      } catch (error) {
        set({ phase: 'failed', error: errorDetail(error) });
      }
    }
  }

  /**
   * Reads a take's frames and sends them into a preview; returns its id,
   * once the preview is queued for analysis, or null if it was given up.
   */
  private async previewOf(
    files: CardFile[],
    set: (change: Partial<PreviewState>) => unknown,
    stale: () => boolean,
  ): Promise<string | null> {
    const durations = files.map((f) => f.info.duration ?? 0);
    const samples = Math.ceil(durations.reduce((a, b) => a + b, 0) / 5);
    if (!samples) throw new Error(this.i18n.t('sdCard.unknownDuration'));
    const opened = await firstValueFrom(this.previewService.open(samples));
    set({ id: opened.id, phase: 'reading', total: samples });
    await sampleTake(
      files.map((f) => f.file),
      durations,
      async (batch) => {
        await firstValueFrom(
          batch.kind === 'runs'
            ? this.previewService.runs(
                opened.id,
                batch.codec,
                batch.config,
                batch.rows,
                batch.runs,
              )
            : this.previewService.frames(opened.id, batch.rows, batch.frames),
        );
      },
      files.map((f) => f.lrv ?? null),
      {
        progress: (done, total, method) => set({ done, total, method }),
        cancelled: stale,
        method: this.readMethod(),
      },
    );
    if (stale()) return null;
    await firstValueFrom(this.previewService.finish(opened.id));
    set({ phase: 'analysing', done: 0, total: 0 });
    return opened.id;
  }

  /** Follows a preview's analysis until its games. */
  private async follow(
    id: string,
    set: (change: Partial<PreviewState>) => unknown,
  ): Promise<void> {
    for (;;) {
      await new Promise((resolve) => setTimeout(resolve, 3000));
      let preview: SplitPreview;
      try {
        preview = await firstValueFrom(this.previewService.get(id));
      } catch {
        continue;
      }
      if (preview.status === 'done') {
        set({ phase: 'done', proposals: preview.proposals });
        return;
      }
      if (preview.status === 'failed') {
        set({ phase: 'failed', error: preview.error });
        return;
      }
      if (set({ done: preview.done, total: preview.samples }) === false) return;
    }
  }

  /** Change de methode de lecture : les apercus repartent de zero. */
  setReadMethod(method: ReadMethod): void {
    this.readMethod.set(method);
    if (this.takes().length && !this.sentCard())
      void this.preview(this.takes());
  }

  /** The card's field applies to all its takes. */
  setCardField(field: number): void {
    this.field.set(field);
    this.takeFields.set({});
  }

  setTakeField(take: string, field: number): void {
    this.takeFields.update((fields) => ({ ...fields, [take]: field }));
  }

  setTakeDay(take: string, day: number): void {
    this.takeDays.update((days) => ({ ...days, [take]: day }));
  }

  /** Records the card, then sends its files into its folder. */
  send(): void {
    const tournament = this.tournament();
    if (!tournament || !this.canSend()) return;
    this.sending.set(true);
    this.cardService
      .create({
        tournament: tournament.pk,
        name: this.name().trim(),
        field_number: this.field(),
        fields_per_take: this.rows().some((row) => row.field !== this.field()),
        clock_offset: this.offset(),
        renamed: false,
        takes: this.rows().map((row) => ({
          take: row.take.take,
          // The original names: the server gives them the card's prefix.
          files: row.take.files.map((f) => f.file.name),
          recorded_at: row.take.recordedAt?.toISOString() ?? null,
          duration: row.take.duration,
          size: row.take.size,
          file_durations: row.take.files.map((f) => f.info.duration ?? 0),
          day_number: row.day,
          field_number: row.field,
          // A take whose preview failed is analysed on its files.
          preview:
            this.previews()[row.take.take]?.phase === 'failed'
              ? null
              : (this.previews()[row.take.take]?.id ?? null),
        })),
      })
      .subscribe({
        next: (card) => {
          this.sending.set(false);
          this.sentCard.set(card);
          this.cardFiles.keep(card.pk, this.picked);
          this.say(
            this.i18n.t('sdCard.cardSaved', {
              where: whereFiles(card, this.i18n.t('sdCard.filePlaceholder')),
            }),
          );
          this.queueSelected(card);
          // The card goes into the list: its panel follows its uploads.
          this.takes.set([]);
          this.sentCard.set(null);
          this.loadCards();
        },
        error: (error) => {
          this.sending.set(false);
          this.say(errorDetail(error), true);
        },
      });
  }

  loadCards(): void {
    const tournament = this.tournament();
    if (!tournament) return;
    this.cardService.list(tournament.pk).subscribe({
      next: (cards) => {
        this.cards.set(cards);
        // While files arrive or an analysis runs, keep following.
        const busy = cards.some(cardBusy);
        if (busy && !this.refresh) {
          this.refresh = setInterval(() => this.loadCards(), 15_000);
        } else if (!busy && this.refresh) {
          clearInterval(this.refresh);
          this.refresh = null;
        }
      },
      error: () => this.cards.set([]),
    });
  }

  private say(text: string, error = false): void {
    this.message.set({ text, error });
  }
}

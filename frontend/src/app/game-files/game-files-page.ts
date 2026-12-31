import { CanDirective } from '../core/auth/can.directive';
import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  OnDestroy,
  OnInit,
  signal,
} from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute } from '@angular/router';
import { ConfirmationService } from 'primeng/api';
import { ButtonModule } from 'primeng/button';
import { ConfirmDialogModule } from 'primeng/confirmdialog';
import { SelectModule } from 'primeng/select';
import { TableModule } from 'primeng/table';
import { TooltipModule } from 'primeng/tooltip';
import { Game } from '../core/models/models';
import {
  actionUrl,
  errorDetail,
  GameFile,
  GameFiles,
  GameFilesService,
} from '../core/services/game-files.service';
import { GamesService } from '../core/services/misc-hateoas-models.service';
import { NavService, tournamentLink } from '../core/services/nav.service';
import { gigabytes } from './game-files';
import { minutes, RushUploadComponent } from './rush-upload';
import { TranslocoPipe } from '@jsverse/transloco';
import { I18nService } from '../core/i18n/i18n.service';

/** A section of the page: a kind of file. */
type Section = {
  key: keyof Omit<GameFiles, 'pending_job'>;
  title: string;
  hint: string;
  color: string;
};

const SECTIONS: Section[] = [
  {
    key: 'rushes',
    title: 'gameFiles.rushes',
    hint: 'gameFiles.rushesHint',
    color: 'var(--file-original)',
  },
  {
    key: 'archive',
    title: 'gameFiles.archive',
    hint: 'gameFiles.archiveHint',
    color: 'var(--file-archive)',
  },
  {
    key: 'proxy',
    title: 'gameFiles.proxy',
    hint: 'gameFiles.proxyHint',
    color: 'var(--file-proxy)',
  },
  {
    key: 'renders',
    title: 'gameFiles.renders',
    hint: 'gameFiles.rendersHint',
    color: 'var(--file-render)',
  },
];

/**
 * What the Disk column says: present, missing, or where the upload stands.
 * A translation key.
 */
export function diskState(file: GameFile): string {
  if (file.on_disk) return 'gameFiles.state.present';
  switch (file.upload) {
    case 'receiving':
      return 'gameFiles.state.receiving';
    case 'received':
      return 'gameFiles.state.received';
    case 'transferring':
      return 'gameFiles.state.transferring';
    case 'failed':
      return 'gameFiles.state.failed';
    default:
      return 'gameFiles.state.absent';
  }
}

/**
 * The camera time as it wrote it: its clock is local, even when marked UTC,
 * so it is shown without conversion.
 */
export function cameraTime(iso: string | undefined): string {
  if (!iso) return '—';
  return iso.slice(0, 16).replace('T', ' ');
}

/** Moves element `index` by `delta` places; the list returned is new. */
export function moved<T>(items: T[], index: number, delta: number): T[] {
  const target = index + delta;
  if (target < 0 || target >= items.length) return items;
  const next = [...items];
  [next[index], next[target]] = [next[target], next[index]];
  return next;
}

/** A game's files as recorded: `files` is a list. */
export function gameSources(game: Game | null): string[] {
  const files = game?.files as unknown;
  return Array.isArray(files) ? files.map(String) : [];
}

/**
 * Les fichiers d'un match : ses sources (a ordonner, ajouter, envoyer,
 * retirer), puis ses rushes, son archive, ses proxy et ses rendus, avec la
 * suppression de chacun quand le serveur l'autorise.
 */
@Component({
  selector: 'app-game-files-page',
  imports: [
    CanDirective,
    TranslocoPipe,
    FormsModule,
    ButtonModule,
    ConfirmDialogModule,
    SelectModule,
    TableModule,
    TooltipModule,
    RushUploadComponent,
  ],
  providers: [ConfirmationService],
  templateUrl: './game-files-page.html',
  styleUrl: './game-files-page.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class GameFilesPageComponent implements OnInit, OnDestroy {
  readonly game = signal<Game | null>(null);
  readonly files = signal<GameFiles | null>(null);
  /** The rushes of the tournament's folder, to add some to the sources. */
  readonly folderRushes = signal<string[]>([]);
  /** The sources as they are edited, before « Save ». */
  readonly sourcesDraft = signal<string[]>([]);
  readonly toAdd = signal<string | null>(null);
  readonly message = signal<{ text: string; error: boolean } | null>(null);
  readonly busy = signal(false);

  readonly sections = SECTIONS;
  protected readonly gigabytes = gigabytes;
  protected readonly minutes = minutes;
  protected readonly diskState = diskState;
  protected readonly cameraTime = cameraTime;

  readonly gameUrl = computed(() => this.game()?._links?.self?.href ?? '');
  readonly tournamentUrl = computed(
    () => tournamentLink(this.game() ?? {})?.url ?? '',
  );
  readonly sourcesChanged = computed(
    () =>
      JSON.stringify(this.sourcesDraft()) !==
      JSON.stringify(gameSources(this.game())),
  );
  /** The folder's rushes the sources do not have yet. */
  readonly addable = computed(() => {
    const taken = new Set(this.sourcesDraft());
    return this.folderRushes().filter((name) => !taken.has(name));
  });
  readonly hasArchive = computed(() =>
    (this.files()?.archive ?? []).some((file) => file.on_disk),
  );

  private readonly i18n = inject(I18nService);
  private route = inject(ActivatedRoute);
  private http = inject(HttpClient);
  private gamesService = inject(GamesService);
  private service = inject(GameFilesService);
  private navService = inject(NavService);
  private confirm = inject(ConfirmationService);

  ngOnInit(): void {
    this.route.queryParamMap.subscribe((params) => {
      const url = params.get('url');
      if (url) this.load(url);
    });
  }

  ngOnDestroy(): void {
    this.navService.clear();
  }

  /** Total of a section, in GB, of the files present. */
  sectionBytes(files: GameFile[]): number {
    return files.reduce(
      (sum, file) => sum + (file.on_disk ? (file.size ?? 0) : 0),
      0,
    );
  }

  move(index: number, delta: number): void {
    this.sourcesDraft.update((names) => moved(names, index, delta));
  }

  remove(name: string): void {
    this.sourcesDraft.update((names) => names.filter((n) => n !== name));
  }

  addExisting(): void {
    const name = this.toAdd();
    if (!name) return;
    this.sourcesDraft.update((names) => [...names, name]);
    this.toAdd.set(null);
  }

  /** A rush sent goes into the folder, and at the end of the sources. */
  onUploaded(name: string): void {
    this.folderRushes.update((names) =>
      names.includes(name) ? names : [...names, name],
    );
    this.sourcesDraft.update((names) =>
      names.includes(name) ? names : [...names, name],
    );
  }

  resetSources(): void {
    this.sourcesDraft.set(gameSources(this.game()));
  }

  saveSources(): void {
    const url = this.gameUrl();
    if (!url) return;
    this.busy.set(true);
    this.service.setSources(url, this.sourcesDraft()).subscribe({
      next: () => {
        this.busy.set(false);
        this.say(
          this.i18n.t(
            this.hasArchive()
              ? 'gameFiles.sourcesSavedArchiveStale'
              : 'gameFiles.sourcesSaved',
          ),
        );
        this.load(url);
      },
      error: (error) => {
        this.busy.set(false);
        this.say(errorDetail(error), true);
      },
    });
  }

  /** Restarts the copy of a received rush into the tournament's folder. */
  retryTransfer(file: GameFile): void {
    const url = this.tournamentUrl();
    if (!url) return;
    this.busy.set(true);
    this.service.retryTransfer(url, file.name).subscribe({
      next: () => {
        this.busy.set(false);
        this.say(this.i18n.t('gameFiles.copyRetried', { name: file.name }));
        this.reloadFiles();
      },
      error: (error) => {
        this.busy.set(false);
        this.say(errorDetail(error), true);
      },
    });
  }

  askDelete(file: GameFile): void {
    const what = file.cut
      ? this.i18n.t('gameFiles.fileOfCut', { name: file.name, cut: file.cut })
      : file.name;
    this.confirm.confirm({
      header: this.i18n.t('gameFiles.deleteHeader'),
      message: this.i18n.t('gameFiles.deleteMessage', {
        what,
        warning: file.warning,
      }),
      icon: 'pi pi-exclamation-triangle',
      acceptLabel: this.i18n.t('common.delete'),
      rejectLabel: this.i18n.t('common.cancel'),
      acceptButtonProps: { severity: 'danger' },
      rejectButtonProps: { text: true },
      accept: () => this.delete(file),
    });
  }

  private delete(file: GameFile): void {
    const url = this.gameUrl();
    if (!url) return;
    this.busy.set(true);
    this.service.delete(url, file).subscribe({
      next: (files) => {
        this.busy.set(false);
        this.files.set(files);
        this.say(this.i18n.t('gameFiles.deleted', { name: file.name }));
      },
      error: (error) => {
        this.busy.set(false);
        this.say(errorDetail(error), true);
        this.reloadFiles();
      },
    });
  }

  private load(url: string): void {
    this.gamesService.get(url).subscribe({
      next: (game) => {
        this.game.set(game);
        this.sourcesDraft.set(gameSources(game));
        this.navService.setGame(
          game.name,
          game._links?.self?.href ?? url,
          tournamentLink(game),
        );
        this.reloadFiles();
        this.loadFolderRushes();
      },
      error: (error) => this.say(errorDetail(error), true),
    });
  }

  private reloadFiles(): void {
    const url = this.gameUrl();
    if (!url) return;
    this.service.list(url).subscribe({
      next: (files) => this.files.set(files),
      error: (error) => this.say(errorDetail(error), true),
    });
  }

  private loadFolderRushes(): void {
    const url = this.tournamentUrl();
    if (!url) return;
    this.http.get<string[]>(actionUrl(url, 'source-files')).subscribe({
      next: (names) => this.folderRushes.set(names),
      error: () => this.folderRushes.set([]),
    });
  }

  private say(text: string, error = false): void {
    this.message.set({ text, error });
  }
}

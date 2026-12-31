import { WheelToTableDirective } from '../core/directives/wheel-to-table';
import { Component, computed, inject, OnInit, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { catchError, forkJoin, map, Observable, of } from 'rxjs';
import { TableModule } from 'primeng/table';
import { ButtonModule } from 'primeng/button';
import { InputTextModule } from 'primeng/inputtext';
import { CheckboxModule } from 'primeng/checkbox';
import { SelectModule } from 'primeng/select';
import { Game, GameOverview, GameStorage } from '../core/models/models';
import {
  DISK_TITLE,
  GameDiskComponent,
  GameFilesComponent,
  GameRendersComponent,
  renderRank,
  totalBytes,
} from '../game-files/game-files';
import { GamesService } from '../core/services/misc-hateoas-models.service';
import { renderPresets } from '../core/services/preset-service';
import { RouterLink } from '@angular/router';
import { RowLinkDirective } from '../core/row-link.directive';
import { TranslocoPipe } from '@jsverse/transloco';
import { I18nService } from '../core/i18n/i18n.service';

/** A yes / no filter; null for « all ». */
type Presence = boolean | null;

/**
 * All the games of all the tournaments, in a single table.
 *
 * The counterpart of a tournament's page, without what only makes sense
 * inside a tournament (field, game number): it is where games to label,
 * archive or propose are looked for, from one tournament to another.
 */
/** The height of a game row, in px: one line of text and its icons. */
export const GAME_ROW_HEIGHT = 36;

@Component({
  selector: 'app-games-overview',
  imports: [
    TranslocoPipe,
    WheelToTableDirective,
    RowLinkDirective,
    RouterLink,
    FormsModule,
    TableModule,
    ButtonModule,
    InputTextModule,
    CheckboxModule,
    SelectModule,
    GameFilesComponent,
    GameRendersComponent,
    GameDiskComponent,
  ],
  templateUrl: './games-overview.html',
  styleUrl: './games-overview.css',
})
export class GamesOverviewComponent implements OnInit {
  /**
   * La hauteur d'une ligne, en px : le defilement virtuel place les lignes
   * en la supposant, la ligne l'impose.
   */
  readonly rowHeight = GAME_ROW_HEIGHT;
  /** The Yes / No choices of the presence filters; empty means « All ». */
  private readonly i18n = inject(I18nService);
  readonly presenceOptions = computed(() => [
    { label: this.i18n.t('primeng.accept'), value: true },
    { label: this.i18n.t('primeng.reject'), value: false },
  ]);

  games = signal<GameOverview[]>([]);
  loading = signal(true);
  proxyQuality = signal<'low' | 'medium' | 'high'>('medium');
  /** What each game keeps on disk, by pk; arrives after the list. */
  storage = signal<Record<string, GameStorage>>({});
  protected readonly diskTitle = DISK_TITLE;
  /** pk des games cochees. */
  selection = signal<Set<number>>(new Set());
  /** Bilan de la derniere action groupee. */
  bulkResult = signal<string | null>(null);

  filterText = signal('');
  filterTournament = signal<string | null>(null);
  filterDay = signal<number | null>(null);
  filterTeam = signal<string | null>(null);
  filterCondition = signal<string | null>(null);
  filterMl = signal<Presence>(null);
  filterProxy = signal<Presence>(null);
  filterArchive = signal<Presence>(null);
  filterYoutube = signal<Presence>(null);

  readonly tournamentOptions = computed(() =>
    distinctSorted(this.games().map((g) => g.tournament)),
  );
  readonly dayOptions = computed(() =>
    distinctSorted(this.games().map((g) => g.day_number ?? 0)),
  );
  readonly teamOptions = computed(() =>
    distinctSorted(
      this.games()
        .flatMap((g) => [g.team1, g.team2])
        .filter(Boolean),
    ),
  );
  readonly conditionOptions = computed(() =>
    distinctSorted(
      this.games()
        .map((g) => g.win_condition)
        .filter(Boolean),
    ),
  );

  /** The games the filters let through. */
  readonly visibleGames = computed(() => {
    const text = this.filterText().trim().toLowerCase();
    const tournament = this.filterTournament();
    const day = this.filterDay();
    const team = this.filterTeam();
    const condition = this.filterCondition();
    const ml = this.filterMl();
    const proxy = this.filterProxy();
    const archive = this.filterArchive();
    const youtube = this.filterYoutube();
    return this.games().filter(
      (game) =>
        (tournament === null || game.tournament === tournament) &&
        (day === null || (game.day_number ?? 0) === day) &&
        (team === null || game.team1 === team || game.team2 === team) &&
        (condition === null || game.win_condition === condition) &&
        (ml === null || game.ml_cuts > 0 === ml) &&
        (proxy === null || game.proxy === proxy) &&
        (archive === null || game.archive === archive) &&
        (youtube === null || game.youtube_render === youtube) &&
        (!text ||
          [
            game.name,
            game.tournament,
            game.team1,
            game.team2,
            game.win_condition,
          ].some((value) => (value ?? '').toLowerCase().includes(text))),
    );
  });

  /** The games checked and visible: the actions only act on what is seen. */
  readonly selectedGames = computed(() =>
    this.visibleGames().filter((g) => this.selection().has(g.pk)),
  );

  /** The visible games, with what the table sorts: the disk space. */
  readonly rows = computed(() =>
    this.visibleGames().map((game) => ({
      ...game,
      day: game.day_number ?? 0,
      renderRank: renderRank(game.renders),
      diskBytes: totalBytes(this.storage()[game.pk]),
    })),
  );
  protected readonly renderPresets = renderPresets;
  private gamesService = inject(GamesService);

  ngOnInit(): void {
    this.load();
  }

  isSelected(game: GameOverview): boolean {
    return this.selection().has(game.pk);
  }

  isAllSelected(): boolean {
    const games = this.visibleGames();
    return games.length > 0 && games.every((g) => this.isSelected(g));
  }

  isPartiallySelected(): boolean {
    return this.selectedGames().length > 0 && !this.isAllSelected();
  }

  toggleSelection(game: GameOverview, checked: boolean): void {
    const next = new Set(this.selection());
    if (checked) next.add(game.pk);
    else next.delete(game.pk);
    this.selection.set(next);
  }

  /** Checks or unchecks the visible games; those the filters hide do not move. */
  toggleAllSelection(checked: boolean): void {
    const next = new Set(this.selection());
    for (const game of this.visibleGames()) {
      if (checked) next.add(game.pk);
      else next.delete(game.pk);
    }
    this.selection.set(next);
  }

  clearFilters(): void {
    this.filterText.set('');
    this.filterTournament.set(null);
    this.filterDay.set(null);
    this.filterTeam.set(null);
    this.filterCondition.set(null);
    this.filterMl.set(null);
    this.filterProxy.set(null);
    this.filterArchive.set(null);
    this.filterYoutube.set(null);
  }

  /** Queues a proxy for each checked game. */
  onRenderSelected(): void {
    const quality = this.proxyQuality();
    this.runOnSelected('bulk.rendersQueued', (game) =>
      this.gamesService.generateProxy(asGame(game), { quality }),
    );
  }

  /** Queues an archive for each checked game; an archive already there answers 409. */
  onArchiveSelected(): void {
    const count = this.selectedGames().length;
    if (!confirm(this.i18n.t('bulk.confirmArchive', { count }))) {
      return;
    }
    this.runOnSelected('bulk.archivesQueued', (game) =>
      this.gamesService.create_archive(asGame(game), {}),
    );
  }

  /** Asks the model for a cut proposal for each checked game. */
  onCreateMlCutSelected(): void {
    this.runOnSelected('bulk.mlCutsQueued', (game) =>
      this.gamesService.ml_cut(asGame(game), {}),
    );
  }

  private load(): void {
    this.gamesService.overview().subscribe({
      next: (games) => {
        this.games.set(games);
        const pks = new Set(games.map((g) => g.pk));
        this.selection.set(
          new Set([...this.selection()].filter((pk) => pks.has(pk))),
        );
        this.loading.set(false);
      },
      error: (e) => {
        console.error('Loading the games failed', e);
        this.loading.set(false);
      },
    });
    this.gamesService.storage().subscribe({
      next: (storage) => this.storage.set(storage),
      error: (e) => console.error('Reading the disk space failed', e),
    });
  }

  /**
   * Runs `action` on each checked game, summarises the result and reloads
   * the table. An error does not stop the others; a 409 counts as skipped.
   */
  private runOnSelected(
    label: string,
    action: (game: GameOverview) => Observable<unknown>,
  ): void {
    const games = this.selectedGames();
    if (!games.length) return;
    this.bulkResult.set(null);
    forkJoin(
      games.map((game) =>
        action(game).pipe(
          map(() => 'ok' as const),
          catchError((e) => {
            if (e?.status === 409) return of('skipped' as const);
            console.error(`Failed for game ${game.pk}`, e);
            return of('failed' as const);
          }),
        ),
      ),
    ).subscribe((results) => {
      const ok = results.filter((r) => r === 'ok').length;
      const skipped = results.filter((r) => r === 'skipped').length;
      const failed = results.filter((r) => r === 'failed').length;
      const parts = [this.i18n.t(label, { count: ok })];
      if (skipped) parts.push(this.i18n.t('bulk.skipped', { count: skipped }));
      if (failed) parts.push(this.i18n.t('bulk.failed', { count: failed }));
      this.bulkResult.set(parts.join(' · '));
      this.load();
    });
  }
}

/** A row carries the actions' links: it is all the service reads. */
function asGame(game: GameOverview): Game {
  return game as unknown as Game;
}

/** Les valeurs distinctes, triees. */
function distinctSorted<T extends number | string>(values: T[]): T[] {
  return [...new Set(values)].sort((a, b) =>
    typeof a === 'number' && typeof b === 'number'
      ? a - b
      : String(a).localeCompare(String(b)),
  );
}

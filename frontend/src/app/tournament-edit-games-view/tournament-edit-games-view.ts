// TypeScript
import {
  Component,
  computed,
  inject,
  OnDestroy,
  OnInit,
  signal,
} from '@angular/core';
import { ActivatedRoute, RouterLink } from '@angular/router';

import { TableModule } from 'primeng/table';
import { TournamentService } from '../core/services/tournament.service';
import {
  Game,
  GameStorage,
  Team,
  Tournament,
  VideoMetadata,
} from '../core/models/models';
import {
  DISK_TITLE,
  GameDiskComponent,
  GameFilesComponent,
  GameRendersComponent,
  renderRank,
  totalBytes,
} from '../game-files/game-files';
import { catchError, forkJoin, map, Observable, of } from 'rxjs';
import { ButtonModule } from 'primeng/button';
import { InputTextModule } from 'primeng/inputtext';
import { CheckboxModule } from 'primeng/checkbox';
import { SelectModule } from 'primeng/select';
import { FormsModule } from '@angular/forms';
import { GamesService } from '../core/services/misc-hateoas-models.service';
import { NavService } from '../core/services/nav.service';
import { renderPresets } from '../core/services/preset-service';
import { gameNumber } from '../game-edit/game-number';
import { RowLinkDirective } from '../core/row-link.directive';
import { RushUploadComponent } from '../game-files/rush-upload';
import { TranslocoPipe } from '@jsverse/transloco';
import { I18nService } from '../core/i18n/i18n.service';

@Component({
  selector: 'app-tournament-edit-games-view',
  imports: [
    TranslocoPipe,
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
    RushUploadComponent,
  ],
  templateUrl: './tournament-edit-games-view.html',
  styleUrl: './tournament-edit-games-view.css',
})
export class TournamentEditGamesView implements OnInit, OnDestroy {
  tournament = signal<Tournament | null>(null);
  games = signal<Game[]>([]);
  /** What each game keeps on disk, by pk; arrives after the list. */
  storage = signal<Record<string, GameStorage>>({});
  protected readonly diskTitle = DISK_TITLE;
  private readonly i18n = inject(I18nService);
  team1_names = signal<Record<string, string>>({});
  team2_names = signal<Record<string, string>>({});
  cuts_count = signal<Record<number, number>>({});
  sourceFiles = signal<string[]>([]);
  selectedSourceFiles = signal<string[]>([]);
  proxyQuality = signal<'low' | 'medium' | 'high_av1'>('medium');
  /** pk of the games checked in the table. */
  selection = signal<Set<number>>(new Set());
  /** Outcome of the last bulk action, for visual feedback. */
  bulkResult = signal<string | null>(null);
  /** The table's filters; null for « all ». */
  filterText = signal('');
  filterField = signal<number | null>(null);
  filterDay = signal<number | null>(null);
  filterGame = signal<number | null>(null);
  filterTeam = signal<string | null>(null);
  filterCondition = signal<string | null>(null);
  /** The values present in the tournament, for the filter lists. */
  readonly fieldOptions = computed(() =>
    distinctSorted(this.games().map((g) => g.field_number ?? 0)),
  );
  readonly dayOptions = computed(() =>
    distinctSorted(this.games().map((g) => g.day_number ?? 0)),
  );
  readonly gameOptions = computed(() =>
    distinctSorted(this.games().map((g) => g.game_number ?? 0)),
  );
  /** The fields and games as choices, padded with zeros as in the number. */
  readonly fieldChoices = computed(() =>
    this.fieldOptions().map((value) => ({
      label: this.pad(value, 2),
      value,
    })),
  );
  readonly gameChoices = computed(() =>
    this.gameOptions().map((value) => ({ label: this.pad(value, 2), value })),
  );
  /** The tournament's teams, whether they play on the left or the right. */
  readonly teamOptions = computed(() =>
    distinctSorted(
      [
        ...Object.values(this.team1_names()),
        ...Object.values(this.team2_names()),
      ].filter(Boolean),
    ),
  );
  readonly conditionOptions = computed(() =>
    distinctSorted(
      this.games()
        .map((g) => g.win_condition ?? '')
        .filter(Boolean),
    ),
  );
  /** The games the filters let through. */
  readonly visibleGames = computed(() => {
    const text = this.filterText().trim().toLowerCase();
    const field = this.filterField();
    const day = this.filterDay();
    const gameNumber = this.filterGame();
    const team = this.filterTeam();
    const condition = this.filterCondition();
    const team1 = this.team1_names();
    const team2 = this.team2_names();
    return this.games().filter(
      (game) =>
        (field === null || (game.field_number ?? 0) === field) &&
        (day === null || (game.day_number ?? 0) === day) &&
        (gameNumber === null || (game.game_number ?? 0) === gameNumber) &&
        (team === null || team1[game.pk] === team || team2[game.pk] === team) &&
        (condition === null || game.win_condition === condition) &&
        (!text || this.matchesText(game, text)),
    );
  });
  newGameName = '';
  selectedSourceFile = '';
  sourceFilePreviewUrl = '';
  /** The visible games, with what the table shows and sorts. */
  readonly rows = computed(() =>
    this.visibleGames().map((game) => ({
      ...game,
      field: game.field_number ?? 0,
      day: game.day_number ?? 0,
      gameNumber: game.game_number ?? 0,
      team1Name: this.team1_names()[game.pk] ?? '',
      team2Name: this.team2_names()[game.pk] ?? '',
      cutsCount: this.cuts_count()[game.pk] ?? 0,
      renderRank: renderRank(game.renders),
      diskBytes: totalBytes(this.storage()[game.pk]),
    })),
  );
  protected readonly renderPresets = renderPresets;
  private route = inject(ActivatedRoute);
  private tournamentService = inject(TournamentService);
  private GameService = inject(GamesService);
  private navService = inject(NavService);

  /**
   * Initializes by reading the tournament URL and loading its videos.
   * Includes basic error handling for both tournament and videos fetch.
   */
  ngOnInit(): void {
    const tournament_url = this.route.snapshot.queryParamMap.get('url');
    if (!tournament_url) return;

    // Load the tournament, then its videos (with error handling)
    this.tournamentService.get(tournament_url).subscribe({
      next: (current_tournament: Tournament | null) => {
        if (!current_tournament) return;
        this.tournament.set(current_tournament);
        this.updateNav(tournament_url);
        this.resetCreateGameForm();
        this.tournament_loaded(current_tournament);
        this.loadSourceFiles(current_tournament);
      },
      error: (e) => {
        console.error('Loading the tournament failed', e);
        return of(null);
      },
    });
    // videos() uses follow() and returns Observable<VideoMetadata[]>
  }

  ngOnDestroy(): void {
    this.navService.clear();
  }

  /** A part of the TTJGG number, padded with zeros. */
  pad(value: number | null | undefined, width: number): string {
    return String(value ?? 0).padStart(width, '0');
  }

  /**
   * Triggers the 'generate_gamse' action on a tournament.
   *
   */
  onGenerateGames(): void {
    const tournament = this.tournament();
    if (!tournament) return;
    this.tournamentService.generate_games(tournament, {}).subscribe({
      next: () => {},
      error: (e) => {
        console.error('Generating the games failed', e);
      },
    });
  }

  onSourceFileSelected(filename: string): void {
    this.selectedSourceFile = filename;
    const tournament = this.tournament();
    if (!tournament || !filename) {
      this.sourceFilePreviewUrl = '';
      return;
    }
    this.sourceFilePreviewUrl = this.tournamentService.sourceFileUrl(
      tournament,
      filename,
    );
  }

  onAddSourceFile(): void {
    const filename = this.selectedSourceFile.trim();
    if (!filename) return;
    const current = this.selectedSourceFiles();
    if (current.includes(filename)) return;
    this.selectedSourceFiles.set([...current, filename]);
  }

  /** A rush sent joins the folder and the files of the game to create. */
  onRushUploaded(filename: string): void {
    if (!this.sourceFiles().includes(filename)) {
      this.sourceFiles.set([...this.sourceFiles(), filename]);
    }
    if (!this.selectedSourceFiles().includes(filename)) {
      this.selectedSourceFiles.set([...this.selectedSourceFiles(), filename]);
    }
  }

  onRemoveSourceFile(filename: string): void {
    this.selectedSourceFiles.set(
      this.selectedSourceFiles().filter((item) => item !== filename),
    );
  }

  onCreateGame(): void {
    const tournament = this.tournament();
    if (!tournament) return;

    const newGameName = this.newGameName.trim();
    const files = this.selectedSourceFiles();

    this.tournamentService
      .create_game(tournament, {
        name: newGameName,
        files: files,
      })
      .subscribe({
        next: () => {
          this.resetCreateGameForm();
          this.tournament_loaded(tournament);
          this.loadSourceFiles(tournament);
        },
        error: (e) => {
          console.error('Creating the game failed', e);
        },
      });
  }

  isSelected(game: Game): boolean {
    return this.selection().has(game.pk);
  }

  isAllSelected(): boolean {
    const games = this.visibleGames();
    return games.length > 0 && games.every((g) => this.isSelected(g));
  }

  isPartiallySelected(): boolean {
    return this.selectedGames().length > 0 && !this.isAllSelected();
  }

  toggleSelection(game: Game, checked: boolean): void {
    const next = new Set(this.selection());
    if (checked) {
      next.add(game.pk);
    } else {
      next.delete(game.pk);
    }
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
    this.filterField.set(null);
    this.filterDay.set(null);
    this.filterGame.set(null);
    this.filterTeam.set(null);
    this.filterCondition.set(null);
  }

  /**
   * The free search: the name, a team (left or right) or the condition
   * contains the text, or the TTJGG number starts with it (`062`: field 6,
   * day 2).
   */
  private matchesText(game: Game, text: string): boolean {
    const number = gameNumber(
      game.field_number,
      game.day_number,
      game.game_number,
    );
    return (
      number.startsWith(text) ||
      [
        game.name,
        this.team1_names()[game.pk],
        this.team2_names()[game.pk],
        game.win_condition,
      ].some((value) => (value ?? '').toLowerCase().includes(text))
    );
  }

  /**
   * The games checked and visible: the bulk actions only act on what is
   * seen. A game checked then hidden by a filter stays so, and comes back
   * checked when the filter is removed.
   */
  selectedGames(): Game[] {
    return this.visibleGames().filter((g) => this.isSelected(g));
  }

  /** Queues a proxy render for each checked game. */
  onRenderSelected(): void {
    const quality = this.proxyQuality();
    this.runOnSelected('bulk.rendersQueued', (game) =>
      this.GameService.generateProxy(game, { quality }),
    );
  }

  /**
   * Met en file un rendu d'archive pour chaque match coche.
   *
   * Un match qui a deja une archive (ou un rendu en attente) repond 409 :
   * il est compte comme ignore plutot qu'en erreur.
   */
  onArchiveSelected(): void {
    const count = this.selection().size;
    if (!confirm(this.i18n.t('bulk.confirmArchive', { count }))) {
      return;
    }
    this.runOnSelected('bulk.archivesQueued', (game) =>
      this.GameService.create_archive(game, {}),
    );
  }

  /**
   * Deletes the YouTube masters already uploaded, for each checked game: they
   * are 4K files that only take room once on YouTube. A master not uploaded
   * yet is kept, and the summary says how many.
   */
  onCleanYoutubeSelected(): void {
    const games = this.selectedGames();
    if (!games.length) return;
    const count = games.length;
    if (!confirm(this.i18n.t('bulk.confirmCleanYoutube', { count }))) return;
    this.bulkResult.set(null);
    forkJoin(
      games.map((game) =>
        this.GameService.clean_youtube_renders(game).pipe(
          catchError((e) => {
            console.error(`Cleaning failed for game ${game.pk}`, e);
            return of(null);
          }),
        ),
      ),
    ).subscribe((results) => {
      const done = results.filter((r) => r !== null);
      const sum = (key: 'deleted' | 'freed' | 'kept') =>
        done.reduce((total, r) => total + r[key], 0);
      const parts = [
        this.i18n.t('bulk.youtubeCleaned', {
          count: sum('deleted'),
          gb: (sum('freed') / 1e9).toFixed(1),
        }),
      ];
      if (sum('kept'))
        parts.push(this.i18n.t('bulk.youtubeKept', { count: sum('kept') }));
      const failed = results.length - done.length;
      if (failed) parts.push(this.i18n.t('bulk.failed', { count: failed }));
      this.bulkResult.set(parts.join(' · '));
    });
  }

  /** Asks the model for a cut proposal for each checked game. */
  onCreateMlCutSelected(): void {
    this.runOnSelected('bulk.mlCutsQueued', (game) =>
      this.GameService.ml_cut(game, {}).pipe(
        map((response) => {
          const counts = { ...this.cuts_count() };
          counts[game.pk] = (counts[game.pk] ?? 0) + 1;
          this.cuts_count.set(counts);
          return response;
        }),
      ),
    );
  }

  /**
   * Runs `action` on each checked game and summarises the result.
   *
   * The errors are absorbed per game so that a failure does not stop the
   * others; a 409 counts as skipped.
   */
  private runOnSelected(
    /** Translation key of the summary, given `count`. */
    label: string,
    action: (game: Game) => Observable<unknown>,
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
    });
  }

  /*
   * loads viedos datas after the tournaent is loaded
   *
   * @param tournament - The tournament to load videos for.
   * */
  private tournament_loaded(tournament: Tournament): void {
    this.tournamentService.games(tournament, true).subscribe({
      next: (games: Game[]) => {
        this.games.set(games);
        const pks = new Set(games.map((g) => g.pk));
        this.selection.set(
          new Set([...this.selection()].filter((pk) => pks.has(pk))),
        );
        games.forEach((v) => this.loadTeamsNames(v));
        games.forEach((v) => this.loadCutsCount(v));
        this.loadStorage(tournament);

        // Load team names and status for each video, and the miniature
        //videos.forEach(v => this.Action(v));
      },

      error: (e) => {
        console.error('Loading the videos failed', e);
        return of([] as VideoMetadata[]);
      },
    });
  }

  private loadSourceFiles(tournament: Tournament): void {
    this.tournamentService.source_files(tournament, true).subscribe({
      next: (files: string[]) => {
        this.sourceFiles.set(files);
        if (!files.length) {
          this.onSourceFileSelected('');
          return;
        }
        if (
          this.selectedSourceFile &&
          files.includes(this.selectedSourceFile)
        ) {
          this.onSourceFileSelected(this.selectedSourceFile);
          return;
        }
        this.onSourceFileSelected(files[0]);
      },
      error: (e) => {
        console.error('Loading the source files failed', e);
      },
    });
  }

  /**
   * Resolves and stores Team 1 and Team 2 names for a given video.
   *
   * @param game - The video metadata entry.
   */
  private loadTeamsNames(game: Game): void {
    this.GameService.team1(game).subscribe({
      next: (team1: Team) => {
        const next1 = { ...this.team1_names() };
        next1[game.pk] = team1.name;
        this.team1_names.set(next1);
      },
      error: (e) => {
        console.error(`team1 failed for video ${game.pk}`, e);
      },
    });
    this.GameService.team2(game).subscribe({
      next: (team2: Team) => {
        const next2 = { ...this.team2_names() };
        next2[game.pk] = team2.name;
        this.team2_names.set(next2);
      },
      error: (e) => {
        console.error(`team2 failed for video ${game.pk}`, e);
      },
    });
  }

  private loadCutsCount(game: Game): void {
    this.GameService.cuts(game).subscribe({
      next: (cuts) => {
        const nextCounts = { ...this.cuts_count() };
        nextCounts[game.pk] = Array.isArray(cuts) ? cuts.length : 0;
        this.cuts_count.set(nextCounts);
      },
      error: (e) => {
        console.error(`cuts failed for video ${game.pk}`, e);
      },
    });
  }

  /**
   * Loads the renditions on disk and the space taken, in one request for the
   * whole tournament.
   */
  private loadStorage(tournament: Tournament): void {
    this.GameService.storage(tournament.pk).subscribe({
      next: (storage) => {
        this.storage.set(storage);
      },
      error: (e) => {
        console.error('Reading the disk space failed', e);
      },
    });
  }

  private updateNav(tournamentUrl: string): void {
    this.navService.setTournament(this.tournament()?.name, tournamentUrl);
    this.navService.setActions([
      {
        labelKey: 'tournaments.syncVideos',
        onClick: () => this.onGenerateGames(),
      },
    ]);
  }

  private resetCreateGameForm(): void {
    this.newGameName = '';
    this.selectedSourceFile = '';
    this.selectedSourceFiles.set([]);
    this.sourceFilePreviewUrl = '';
    this.sourceFiles.set([]);
  }
}

/** Les valeurs distinctes, triees. */
function distinctSorted<T extends number | string>(values: T[]): T[] {
  return [...new Set(values)].sort((a, b) =>
    typeof a === 'number' && typeof b === 'number'
      ? a - b
      : String(a).localeCompare(String(b)),
  );
}

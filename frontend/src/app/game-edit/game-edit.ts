import { WinConditionInputComponent } from './win-condition-input/win-condition-input';
import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  OnDestroy,
  OnInit,
  signal,
} from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute } from '@angular/router';
import { Game, Team } from '../core/models/models';
import {
  GamesService,
  TeamService,
} from '../core/services/misc-hateoas-models.service';
import { NavService, tournamentLink } from '../core/services/nav.service';
import { segmentLabel } from './game-segment';
import { ButtonModule } from 'primeng/button';
import { InputTextModule } from 'primeng/inputtext';
import { SelectModule } from 'primeng/select';
import { GameEditCutsComponent } from './game-edit-cuts/game-edit-cuts';
import { TeamSelectComponent } from '../game-miniature/team-select/team-select';
import { TeamCreateComponent } from './team-create/team-create';
import { formatSetScores, pairStartScore, parseSetScores } from './scoreboard';
import {
  GAME_NUMBER_MAX,
  gameName,
  gameNumber,
  numberPart,
} from './game-number';
import {
  defaultTimeLimit,
  NO_TIME_LIMIT,
  TIME_LIMITS,
  timeLimitFromServer,
  timeLimitLabel,
  timeLimitToServer,
  winConditionText,
} from './match-conditions';
import { TranslocoPipe } from '@jsverse/transloco';
import { I18nService } from '../core/i18n/i18n.service';
import { MsgPipe } from '../core/i18n/msg.pipe';

@Component({
  selector: 'app-game-edit',
  standalone: true,
  imports: [
    TranslocoPipe,
    MsgPipe,
    CommonModule,
    FormsModule,
    ButtonModule,
    InputTextModule,
    SelectModule,
    GameEditCutsComponent,
    TeamSelectComponent,
    TeamCreateComponent,
    WinConditionInputComponent,
  ],
  templateUrl: './game-edit.html',
  styleUrl: './game-edit.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class GameEditComponent implements OnInit, OnDestroy {
  game = signal<Game | null>(null);
  nameDraft = signal('');

  teams = signal<Team[]>([]);
  team1Draft = signal<string | null>(null);
  team2Draft = signal<string | null>(null);
  conditionDraft = signal('');
  setsToWinDraft = signal<number | null>(null);
  /** Starting scores as they are typed: `10-3`, one dash per set. */
  startTeam1Draft = signal('');
  startTeam2Draft = signal('');
  /** Field, day and game of the day: the game's TTJGG number. */
  fieldNumberDraft = signal<number | null>(null);
  dayNumberDraft = signal<number | null>(null);
  gameNumberDraft = signal<number | null>(null);
  winConditionDraft = signal('');
  timeLimitDraft = signal<number>(NO_TIME_LIMIT);
  readonly timeLimits = TIME_LIMITS;
  readonly timeLimitLabel = timeLimitLabel;
  private readonly i18n = inject(I18nService);
  readonly timeLimitChoices = computed(() =>
    TIME_LIMITS.map((minutes) => ({
      label: this.i18n.msg(timeLimitLabel(minutes)),
      value: minutes,
    })),
  );
  /** All the usual conditions, those starting with the typed text first. */
  /** The number as it will open the name of the renders. */
  numberPreview = computed(() =>
    gameNumber(
      this.fieldNumberDraft(),
      this.dayNumberDraft(),
      this.gameNumberDraft(),
    ),
  );
  readonly numberMax = GAME_NUMBER_MAX;
  /** Where the game sits in its rushes, when it only takes part of them. */
  readonly segment = computed(() => {
    const game = this.game();
    return game ? segmentLabel(game) : null;
  });
  private route = inject(ActivatedRoute);
  private gamesService = inject(GamesService);
  private navService = inject(NavService);
  private teamService = inject(TeamService);

  ngOnInit(): void {
    this.route.queryParamMap.subscribe((params) => {
      const url = params.get('url');
      if (!url) return;

      this.teamService.list().subscribe({
        next: (teams) => this.teams.set(teams),
        error: (e) => console.error('Loading the teams failed', e),
      });
      this.gamesService.get(url).subscribe({
        next: (game) => {
          this.game.set(game);
          this.resetDrafts(game);
          this.updateNav(game);
        },
        error: (e) => console.error('Loading the game failed', e),
      });
    });
  }

  ngOnDestroy(): void {
    this.navService.clear();
  }

  /**
   * Fills in the name from the number, the teams and the short condition as
   * they are on screen. Nothing is saved before « Save ».
   */
  onGenerateName(): void {
    const team = (href: string | null) =>
      this.teams().find((t) => t._links?.self?.href === href) ?? null;
    this.nameDraft.set(
      gameName(
        this.numberPreview(),
        team(this.team1Draft()),
        team(this.team2Draft()),
        this.winConditionDraft(),
      ),
    );
  }

  /**
   * Follows the short condition, and preselects the time limit that goes
   * with it when the code is known. It stays editable afterwards.
   */
  onWinConditionChange(value: string): void {
    this.winConditionDraft.set(value);
    const timeLimit = defaultTimeLimit(value);
    if (timeLimit !== undefined) this.timeLimitDraft.set(timeLimit);
  }

  /**
   * Writes the win condition from the short condition and the time limit on
   * screen. An unreadable short condition touches nothing. Nothing is saved
   * before « Save ».
   */
  onGenerateCondition(): void {
    const text = winConditionText(
      this.winConditionDraft(),
      this.timeLimitDraft(),
    );
    if (text !== null) this.conditionDraft.set(text);
  }

  onSaveNameTeam(): void {
    const current = this.game();
    if (!current) return;
    const nextName = this.nameDraft().trim();
    //if (!nextName || nextName === current.name) return;

    const sets = Number(this.setsToWinDraft());
    const payload = {
      name: nextName,
      team1: this.team1Draft(),
      team2: this.team2Draft(),
      condition: this.conditionDraft().trim(),
      sets_to_win: Number.isInteger(sets) && sets > 0 ? sets : null,
      start_score:
        pairStartScore(
          parseSetScores(this.startTeam1Draft()),
          parseSetScores(this.startTeam2Draft()),
        ) ?? null,
      field_number: numberPart(this.fieldNumberDraft(), GAME_NUMBER_MAX.field),
      day_number: numberPart(this.dayNumberDraft(), GAME_NUMBER_MAX.day),
      game_number: numberPart(this.gameNumberDraft(), GAME_NUMBER_MAX.game),
      win_condition: this.winConditionDraft().trim(),
      time_limit: timeLimitToServer(this.timeLimitDraft()),
    };

    this.gamesService.update(current, payload).subscribe({
      next: (game) => {
        this.game.set(game);
        this.resetDrafts(game);
      },
      error: (e) => console.error('Saving the name failed', e),
    });
  }

  /**
   * Swaps the two teams and saves right away.
   *
   * The order is not cosmetic: team 1 is the one starting on the left, so it
   * gets a point scored `left`. Getting the order wrong reverses the whole
   * scoreboard of the edit, and it only shows when watching the whole video.
   */
  /**
   * Adds the team just created to the list and puts it on the side it was
   * created from. Nothing is saved on the game before « Save », as for a
   * team chosen in the list.
   */
  onTeamCreated(slot: 1 | 2, team: Team): void {
    this.teams.set(
      [...this.teams(), team].sort((a, b) =>
        (a.name ?? '').localeCompare(b.name ?? ''),
      ),
    );
    const href = team._links?.self?.href ?? null;
    (slot === 1 ? this.team1Draft : this.team2Draft).set(href);
  }

  onSwapTeams(): void {
    const team1 = this.team1Draft();
    this.team1Draft.set(this.team2Draft());
    this.team2Draft.set(team1);
    // The starting score belongs to the teams, not the sides: it follows.
    const start1 = this.startTeam1Draft();
    this.startTeam1Draft.set(this.startTeam2Draft());
    this.startTeam2Draft.set(start1);
    this.onSaveNameTeam();
  }

  /**
   * Pads the team with fewer sets with zeros on the right, when leaving the
   * field: while typing, `10-` would become `10-0` before the 3 is typed.
   */
  padStartScores(): void {
    const start = pairStartScore(
      parseSetScores(this.startTeam1Draft()),
      parseSetScores(this.startTeam2Draft()),
    );
    this.startTeam1Draft.set(formatSetScores(start?.team1));
    this.startTeam2Draft.set(formatSetScores(start?.team2));
  }

  /** Puts the fields back on what the saved game says. */
  private resetDrafts(game: Game): void {
    this.nameDraft.set(game.name ?? '');
    this.team1Draft.set(game._links?.team1?.href ?? null);
    this.team2Draft.set(game._links?.team2?.href ?? null);
    this.conditionDraft.set(game.condition ?? '');
    this.setsToWinDraft.set(game.sets_to_win ?? null);
    this.startTeam1Draft.set(formatSetScores(game.start_score?.team1));
    this.startTeam2Draft.set(formatSetScores(game.start_score?.team2));
    this.fieldNumberDraft.set(game.field_number ?? 0);
    this.dayNumberDraft.set(game.day_number ?? 0);
    this.gameNumberDraft.set(game.game_number ?? 0);
    this.winConditionDraft.set(game.win_condition ?? '');
    this.timeLimitDraft.set(timeLimitFromServer(game.time_limit));
  }

  private updateNav(game: Game) {
    const gameUrl = game._links?.self?.href;
    if (!gameUrl) {
      this.navService.clear();
      return;
    }
    this.navService.setGame(game.name, gameUrl, tournamentLink(game));
  }
}

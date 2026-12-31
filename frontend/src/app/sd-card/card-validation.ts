import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  ElementRef,
  inject,
  OnDestroy,
  OnInit,
  signal,
  untracked,
  viewChild,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { SelectModule } from 'primeng/select';
import { ButtonModule } from 'primeng/button';
import { CheckboxModule } from 'primeng/checkbox';
import { InputTextModule } from 'primeng/inputtext';
import { SelectButtonModule } from 'primeng/selectbutton';
import { Game, Team, Tournament } from '../core/models/models';
import { Card, CardService, CardTake } from '../core/services/card.service';
import { errorDetail } from '../core/services/game-files.service';
import { TeamService } from '../core/services/misc-hateoas-models.service';
import { NavService } from '../core/services/nav.service';
import { TournamentService } from '../core/services/tournament.service';
import {
  GAME_NUMBER_MAX,
  gameName,
  gameNumber,
} from '../game-edit/game-number';
import { WinConditionInputComponent } from '../game-edit/win-condition-input/win-condition-input';
import { clock } from '../game-edit/game-segment';
import { UploadQueues } from '../game-files/upload-queue';
import { TeamSelectComponent } from '../game-miniature/team-select/team-select';
import { CardFilesService, LocalChapter } from './card-files';
import {
  Draft,
  draftsOf,
  gameNumbers,
  locate,
  offsets,
  parseTimecode,
  Problem,
  problems,
  timecode,
} from './validation';
import { TranslocoPipe } from '@jsverse/transloco';
import { I18nService } from '../core/i18n/i18n.service';

/** A game added by hand lasts this long by default, in seconds. */
const NEW_GAME_SECONDS = 20 * 60;
/** The step of the model's curve, in seconds (that of the lane). */
const CURVE_STEP = 5;

/** What is looked at: a take, or all the takes of a day end to end. */
export type ViewMode = 'take' | 'day';

/**
 * Validate a card's games: the player plays a take, or a whole day (its
 * takes end to end, a stop marked between two); below, the model's curve
 * and the games; on the right, a sheet per game. A game may start in a take
 * and end in a following one, when the camera was stopped and restarted.
 * Creating makes the games, cut to their part of the rushes, and queues
 * their proxy (the archive is asked for on the game's page).
 */
/** Where the last card analysed of a tournament is kept. */
function lastCardKey(tournamentUrl: string): string {
  return `analysis-card:${tournamentUrl}`;
}

@Component({
  selector: 'app-card-validation',
  imports: [
    TranslocoPipe,
    FormsModule,
    RouterLink,
    ButtonModule,
    CheckboxModule,
    InputTextModule,
    SelectButtonModule,
    TeamSelectComponent,
    WinConditionInputComponent,
    SelectModule,
  ],
  templateUrl: './card-validation.html',
  styleUrl: './card-validation.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class CardValidationComponent implements OnInit, OnDestroy {
  readonly tournament = signal<Tournament | null>(null);
  readonly card = signal<Card | null>(null);
  /** The tournament's cards, to go from one to the other. */
  readonly cards = signal<Card[]>([]);
  /** Le tournoi n'a aucune carte a analyser. */
  readonly noCard = signal(false);
  readonly teams = signal<Team[]>([]);
  readonly games = signal<Game[]>([]);
  readonly mode = signal<ViewMode>('take');
  /** The take or day looked at, depending on the mode. */
  readonly viewIndex = signal(0);
  readonly drafts = signal<Draft[]>([]);
  /** The player's instant, on the view's time (takes end to end). */
  readonly position = signal(0);
  readonly busy = signal(false);
  readonly message = signal<{ text: string; error: boolean } | null>(null);
  readonly created = signal<Game[]>([]);
  /** The chapters of each take on the PC, per take. */
  readonly local = signal<Map<number, LocalChapter[]>>(new Map());
  /** Read the `.LRV` (light) rather than the original videos. */
  readonly useLrv = signal(true);
  /** What the player reads: the PC's files, never the server. */
  readonly urls = signal<string[]>([]);

  private readonly i18n = inject(I18nService);
  protected readonly clock = clock;
  protected readonly timecode = timecode;
  protected readonly numberMax = GAME_NUMBER_MAX;
  protected readonly modes = computed(() => [
    { value: 'take', label: this.i18n.t('validation.byTake') },
    { value: 'day', label: this.i18n.t('validation.wholeDay') },
  ]);
  /** The game hovered, on the curve or in the list: both light up. */
  readonly hovered = signal<string | null>(null);
  /** The player is playing: its button shows pause. */
  readonly playing = signal(false);
  private readonly video = viewChild<ElementRef<HTMLVideoElement>>('player');
  private loadedFile = -1;
  private pendingSeek: number | null = null;
  private counter = 0;

  /** The card's takes, in filming order. */
  readonly takes = computed(() =>
    [...(this.card()?.takes ?? [])].sort((a, b) => a.order - b.order),
  );
  /** The card's days, in order. */
  readonly days = computed(() =>
    [...new Set(this.takes().map((t) => t.day_number))].sort((a, b) => a - b),
  );
  /** The view's takes, in order. */
  readonly viewTakes = computed((): CardTake[] => {
    const takes = this.takes();
    if (this.mode() === 'take') {
      const take = takes[this.viewIndex()];
      return take ? [take] : [];
    }
    const day = this.days()[this.viewIndex()];
    return takes.filter((t) => t.day_number === day);
  });
  /** The choice at the top: the takes or the days, the one looked at highlighted. */
  readonly viewChoices = computed(() =>
    this.mode() === 'take'
      ? this.takes().map((take, index) => ({
          index,
          label: this.i18n.t('validation.takeChoice', {
            take: take.take,
            day: take.day_number,
            duration: clock(take.duration),
            count: take.proposals.length,
          }),
        }))
      : this.days().map((day, index) => {
          const takes = this.takes().filter((t) => t.day_number === day);
          const length = takes.reduce((sum, t) => sum + t.duration, 0);
          return {
            index,
            label: this.i18n.t('validation.dayChoice', {
              day: day || '?',
              count: takes.length,
              duration: clock(length),
            }),
          };
        }),
  );

  // --- le temps : chapitres, prises, vue -----------------------------------

  /** La duree de chaque chapitre d'une prise : lue sur le PC, sinon a l'envoi. */
  chapterDurations(take: CardTake): number[] {
    const local = this.local().get(take.pk);
    return take.files.map(
      (_, i) => local?.[i]?.duration ?? take.durations[i] ?? 0,
    );
  }

  /** The duration of a take. */
  length(take: CardTake): number {
    return (
      this.chapterDurations(take).reduce((sum, d) => sum + d, 0) ||
      take.duration
    );
  }

  /** Where each take starts on the time of the whole card. */
  private readonly cardStarts = computed(() => {
    const starts = new Map<number, number>();
    let at = 0;
    for (const take of this.takes()) {
      starts.set(take.pk, at);
      at += this.length(take);
    }
    return starts;
  });
  /** Where each take of the view starts on the view's time. */
  readonly viewStarts = computed(() => {
    const starts = new Map<number, number>();
    let at = 0;
    for (const take of this.viewTakes()) {
      starts.set(take.pk, at);
      at += this.length(take);
    }
    return starts;
  });
  readonly total = computed(() =>
    this.viewTakes().reduce((sum, take) => sum + this.length(take), 0),
  );
  /** The view's chapters end to end, for the player. */
  readonly durations = computed(() =>
    this.viewTakes().flatMap((take) => this.chapterDurations(take)),
  );
  /** The stops between two takes of the view: their place, the take that follows. */
  readonly cuts = computed(() =>
    this.viewTakes()
      .slice(1)
      .map((take) => ({ at: this.viewStarts().get(take.pk) ?? 0, take })),
  );

  private takeByPk(pk: number): CardTake | undefined {
    return this.takes().find((t) => t.pk === pk);
  }

  /** An instant of a take on the view's time; null outside the view. */
  toView(take: number, seconds: number): number | null {
    const start = this.viewStarts().get(take);
    return start === undefined ? null : start + seconds;
  }

  /** The take, and the instant in it, of an instant of the view. */
  fromView(at: number): { take: number; seconds: number } | null {
    const takes = this.viewTakes();
    let found = takes[0];
    for (const take of takes) {
      if ((this.viewStarts().get(take.pk) ?? 0) <= at) found = take;
    }
    if (!found) return null;
    const seconds = at - (this.viewStarts().get(found.pk) ?? 0);
    return {
      take: found.pk,
      seconds: Math.min(Math.max(seconds, 0), this.length(found)),
    };
  }

  /** The start of a game on the view: 0 if it is in an earlier take. */
  viewStart(draft: Draft): number {
    return this.toView(draft.take, draft.start) ?? 0;
  }

  /** The end of a game on the view: the end if it is in a later take. */
  viewEnd(draft: Draft): number {
    return this.toView(draft.endTake, draft.end) ?? this.total();
  }

  /** The take a bound falls in, when it is outside the view; empty otherwise. */
  outside(draft: Draft, bound: 'start' | 'end'): string {
    const pk = bound === 'start' ? draft.take : draft.endTake;
    if (this.viewStarts().has(pk)) return '';
    return this.i18n.t('validation.inTake', {
      take: this.takeByPk(pk)?.take ?? '?',
    });
  }

  /** A game over several takes: the takes it crosses. */
  spansTakes(draft: Draft): string {
    if (draft.take === draft.endTake) return '';
    const from = this.takeByPk(draft.take)?.order ?? 0;
    const to = this.takeByPk(draft.endTake)?.order ?? 0;
    return this.takes()
      .filter((t) => from <= t.order && t.order <= to)
      .map((t) => t.take)
      .join(' + ');
  }

  readonly viewDrafts = computed(() => {
    const view = new Set(this.viewTakes().map((t) => t.pk));
    return this.drafts()
      .filter((d) => view.has(d.take) || view.has(d.endTake))
      .sort((a, b) => this.viewStart(a) - this.viewStart(b));
  });

  /** The model's curve, as SVG points over 1000 wide and 100 high. */
  readonly curvePoints = computed(() => {
    const total = this.total() || 1;
    return this.viewTakes()
      .flatMap((take) => {
        const start = this.viewStarts().get(take.pk) ?? 0;
        return take.curve.map(
          (p, i) =>
            `${((start + i * CURVE_STEP) / total) * 1000},${100 - p * 100}`,
        );
      })
      .join(' ');
  });
  readonly numbers = computed(() => {
    const order = new Map(this.takes().map((t) => [t.pk, t.order]));
    return gameNumbers(
      this.drafts().map((d) => ({ ...d, takeOrder: order.get(d.take) ?? 0 })),
      this.games().map((g) => ({
        field: g.field_number ?? 0,
        day: g.day_number ?? 0,
        game: g.game_number ?? 0,
      })),
    );
  });
  /** The game the player is in. */
  readonly playingIn = computed(
    () =>
      this.viewDrafts().find(
        (d) =>
          this.viewStart(d) <= this.position() &&
          this.position() < this.viewEnd(d),
      )?.key ?? null,
  );
  /** The files of all the view's takes are on the PC. */
  /**
   * A card imported from the disk only has its files on the server: the
   * player reads them there. That of a card sent reads them on this PC.
   */
  readonly fromServer = computed(() => this.card()?.source === 'disk');
  readonly hasLocal = computed(
    () =>
      !!this.viewTakes().length &&
      (this.fromServer() ||
        this.viewTakes().every((t) => this.local().has(t.pk))),
  );
  readonly hasLrv = computed(() =>
    this.fromServer()
      ? !!this.viewTakes().length &&
        this.viewTakes().every(
          (t) =>
            t.lrv_urls.length === t.files.length &&
            t.lrv_urls.every((url) => !!url),
        )
      : this.hasLocal() &&
        this.viewTakes().every((t) =>
          (this.local().get(t.pk) ?? []).every((c) => !!c.lrv),
        ),
  );

  private route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  private cardService = inject(CardService);
  private tournamentService = inject(TournamentService);
  private teamService = inject(TeamService);
  private navService = inject(NavService);
  private cardFiles = inject(CardFilesService);
  private queues = inject(UploadQueues);
  /** The upload of the card's files, if it happened in this tab. */
  readonly upload = computed(() => {
    const card = this.card();
    const queue = card ? this.queues.find(`card-${card.pk}`) : undefined;
    return queue?.rows().length ? queue : null;
  });

  constructor() {
    // The player loads its video as soon as it exists and its addresses are
    // there, in any order: for a card coming from the disk, the addresses
    // arrive before the page has shown the player.
    effect(() => {
      const player = this.video();
      const urls = this.urls();
      if (player && urls.length && this.loadedFile < 0) {
        untracked(() => this.seek(this.position()));
      }
    });
  }

  ngOnInit(): void {
    this.route.queryParamMap.subscribe((params) => {
      const url = params.get('url');
      const asked = Number(params.get('card'));
      if (!url) return;
      // `&mode=day` ouvre la journee entiere.
      if (params.get('mode') === 'day') this.mode.set('day');
      this.tournamentService.get(url).subscribe((tournament) => {
        if (!tournament) return;
        this.tournament.set(tournament);
        this.navService.setTournament(tournament.name, url, true);
        // The tournament's cards: the Analysis tab arrives without a card, it
        // takes back the last one opened, otherwise the newest.
        this.cardService.list(tournament.pk).subscribe((cards) => {
          this.cards.set(cards);
          if (asked) return;
          const last = Number(localStorage.getItem(lastCardKey(url)));
          const card =
            cards.find((c) => c.pk === last) ??
            [...cards].sort((a, b) => b.pk - a.pk)[0];
          if (card) this.loadCard(card.pk);
          else this.noCard.set(true);
        });
        this.tournamentService
          .games(tournament)
          .subscribe((games) => this.games.set(games));
      });
      this.teamService.list().subscribe((teams) => this.teams.set(teams));
      if (asked) this.loadCard(asked);
    });
  }

  ngOnDestroy(): void {
    this.navService.clear();
    this.revoke();
  }

  /** The card's files, chosen again on the PC after a reload. */
  onPicked(input: HTMLInputElement): void {
    const card = this.card();
    if (!card) return;
    this.cardFiles.keep(card.pk, Array.from(input.files ?? []));
    input.value = '';
    void this.loadLocal();
  }

  setUseLrv(value: boolean): void {
    this.useLrv.set(value);
    this.showLocal(this.position());
  }

  setMode(mode: ViewMode): void {
    // Keep what was looked at: the take, or its day.
    const take = this.viewTakes()[0];
    this.mode.set(mode);
    this.viewIndex.set(
      mode === 'take'
        ? Math.max(this.takes().indexOf(take), 0)
        : Math.max(this.days().indexOf(take?.day_number ?? 0), 0),
    );
    this.changeView();
  }

  selectView(index: number): void {
    this.viewIndex.set(index);
    this.changeView();
  }

  private changeView(): void {
    this.loadedFile = -1;
    this.position.set(0);
    void this.loadLocal();
  }

  /** Looks on the PC for the chapters of the card's takes. */
  private async loadLocal(): Promise<void> {
    const card = this.card();
    if (!card) return;
    if (this.fromServer()) {
      this.showLocal(this.position());
      return;
    }
    const found = new Map<number, LocalChapter[]>();
    for (const take of card.takes) {
      const chapters = await this.cardFiles.chapters(
        card.pk,
        card.folder,
        take,
      );
      if (chapters) found.set(take.pk, chapters);
    }
    this.local.set(found);
    if (!this.hasLocal()) {
      this.revoke();
      return;
    }
    this.showLocal(this.position());
  }

  private showLocal(at: number): void {
    if (!this.hasLocal()) return;
    this.revoke();
    if (this.fromServer()) {
      // The light copies when they are there: faster to go through.
      const lrv = this.useLrv() && this.hasLrv();
      this.urls.set(
        this.viewTakes().flatMap((take) =>
          lrv ? take.lrv_urls.map((url) => url ?? '') : take.urls,
        ),
      );
      this.loadedFile = -1;
      setTimeout(() => this.seek(at));
      return;
    }
    const lrv = this.useLrv() && this.hasLrv();
    this.urls.set(
      this.viewTakes().flatMap((take) =>
        (this.local().get(take.pk) ?? []).map((c) =>
          URL.createObjectURL(lrv && c.lrv ? c.lrv : c.video),
        ),
      ),
    );
    this.loadedFile = -1;
    setTimeout(() => this.seek(at));
  }

  private revoke(): void {
    for (const url of this.urls()) {
      if (url.startsWith('blob:')) URL.revokeObjectURL(url);
    }
    this.urls.set([]);
  }

  number(draft: Draft): string {
    return gameNumber(
      draft.field,
      draft.day,
      this.numbers().get(draft.key) ?? 0,
    );
  }

  /** The name of a game already created, as the server keeps it. */
  createdName(draft: Draft): string {
    const game = this.games().find((g) => String(g.pk) === draft.game);
    return game?.name ?? this.name(draft);
  }

  /** The name, when it says more than the number (teams, a condition). */
  extraName(draft: Draft): string {
    const name = this.name(draft);
    return name === this.number(draft) ? '' : name;
  }

  name(draft: Draft): string {
    const team = (href: string | null) =>
      this.teams().find((t) => t._links?.self?.href === href) ?? null;
    return gameName(
      this.number(draft),
      team(draft.team1),
      team(draft.team2),
      draft.winCondition,
    );
  }

  // --- lecteur : les chapitres bout a bout ---------------------------------

  seek(at: number): void {
    const player = this.video()?.nativeElement;
    const urls = this.urls();
    this.position.set(Math.min(Math.max(at, 0), this.total()));
    if (!player || !urls.length) return;
    const { file, time } = locate(this.durations(), Math.max(at, 0));
    if (file !== this.loadedFile) {
      this.loadedFile = file;
      this.pendingSeek = time;
      player.src = urls[file];
      player.load();
    } else {
      player.currentTime = time;
    }
  }

  onPlay(playing: boolean): void {
    this.playing.set(playing);
  }

  onLoaded(): void {
    const player = this.video()?.nativeElement;
    if (player && this.pendingSeek !== null) {
      player.currentTime = this.pendingSeek;
      this.pendingSeek = null;
    }
  }

  onTime(): void {
    const player = this.video()?.nativeElement;
    if (!player || this.loadedFile < 0) return;
    this.position.set(
      offsets(this.durations())[this.loadedFile] + player.currentTime,
    );
  }

  /** At the end of a chapter, the next one follows, next take included. */
  onEnded(): void {
    const next = this.loadedFile + 1;
    if (next >= this.urls().length) return;
    this.seek(offsets(this.durations())[next]);
    this.video()?.nativeElement.play();
  }

  onCurveClick(event: MouseEvent): void {
    const target = event.currentTarget as SVGElement;
    const box = target.getBoundingClientRect();
    this.seek(((event.clientX - box.left) / box.width) * this.total());
  }

  togglePlay(): void {
    const player = this.video()?.nativeElement;
    if (!player) return;
    if (player.paused) void player.play();
    else player.pause();
  }

  // --- fiches ---------------------------------------------------------------

  update(draft: Draft, change: Partial<Draft>): void {
    this.drafts.update((drafts) =>
      drafts.map((d) => (d.key === draft.key ? { ...d, ...change } : d)),
    );
  }

  /** Puts a bound at an instant of the view: it takes its take with it. */
  private setAt(draft: Draft, bound: 'start' | 'end', at: number): void {
    const place = this.fromView(at);
    if (!place) return;
    this.update(
      draft,
      bound === 'start'
        ? { take: place.take, start: place.seconds }
        : { endTake: place.take, end: place.seconds },
    );
  }

  /** A bound typed as a timecode, on the view's time. */
  setBound(draft: Draft, bound: 'start' | 'end', text: string): void {
    const seconds = parseTimecode(text);
    if (seconds !== null) this.setAt(draft, bound, seconds);
  }

  /** A bound at the player's instant. */
  setHere(draft: Draft, bound: 'start' | 'end'): void {
    this.setAt(draft, bound, this.position());
  }

  /** The game number typed; empty, it goes back to following the others. */
  setGameNumber(draft: Draft, value: unknown): void {
    const number = Number(value);
    this.update(draft, {
      gameNumber:
        value === '' || value === null || !Number.isFinite(number)
          ? null
          : Math.min(Math.max(Math.round(number), 0), GAME_NUMBER_MAX.game),
    });
  }

  /** Brings back the bounds the model had proposed, in its take. */
  reset(draft: Draft): void {
    if (draft.proposed) {
      this.update(draft, { ...draft.proposed, endTake: draft.take });
    }
  }

  /** Brings back all the model's proposals for the view's takes. */
  resetView(): void {
    const card = this.card();
    if (!card) return;
    for (const take of this.viewTakes()) {
      const fresh = draftsOf(take, card.field_number);
      this.drafts.update((drafts) => [
        ...drafts.filter((d) => d.take !== take.pk || d.game),
        ...fresh.filter((f) => !drafts.some((d) => d.key === f.key && d.game)),
      ]);
    }
  }

  remove(draft: Draft): void {
    this.drafts.update((drafts) => drafts.filter((d) => d.key !== draft.key));
  }

  addGame(): void {
    const card = this.card();
    const start = this.fromView(this.position());
    const end = this.fromView(
      Math.min(this.position() + NEW_GAME_SECONDS, this.total()),
    );
    const take = start && this.takeByPk(start.take);
    if (!card || !start || !end || !take) return;
    this.counter += 1;
    this.drafts.update((drafts) => [
      ...drafts,
      {
        key: `n${this.counter}`,
        take: start.take,
        proposal: null,
        start: Math.floor(start.seconds),
        end: Math.floor(end.seconds),
        endTake: end.take,
        proposed: null,
        field: take.field_number ?? card.field_number,
        day: take.day_number,
        gameNumber: null,
        team1: null,
        team2: null,
        winCondition: '',
        game: null,
      },
    ]);
  }

  /** The view's games not created yet. */
  readonly pending = computed(() => this.viewDrafts().filter((d) => !d.game));

  /** What each sheet must fix, by key. */
  readonly issues = computed(() => {
    const others = this.drafts().filter((d) => !d.game);
    const taken = new Set(
      this.games().map((g) =>
        gameNumber(g.field_number ?? 0, g.day_number ?? 0, g.game_number ?? 0),
      ),
    );
    const take = (pk: number) => this.takeByPk(pk);
    return new Map(
      this.pending().map((draft) => [
        draft.key,
        problems(draft, {
          length: (pk) => {
            const t = take(pk);
            return t ? this.length(t) : 0;
          },
          at: (pk, seconds) => (this.cardStarts().get(pk) ?? 0) + seconds,
          day: (pk) => take(pk)?.day_number ?? 0,
          others,
          taken,
          number: (d) => this.number(d),
          game: (d) => this.numbers().get(d.key) ?? 0,
        }),
      ]),
    );
  });

  /** Why « Create all » is disabled, sheet by sheet; empty if it is not. */
  readonly blocking = computed(() =>
    this.pending()
      .filter((d) => this.issues().get(d.key)?.length)
      .map(
        (d) =>
          `${this.number(d)} : ${(this.issues().get(d.key) ?? [])
            .map((p) => this.i18n.msg(p))
            .join(' ')}`,
      )
      .join('\n'),
  );

  /** What is wrong in a part of a sheet; empty if all is well. */
  problemsOf(draft: Draft, part: Problem['part']): string {
    return (this.issues().get(draft.key) ?? [])
      .filter((p) => p.part === part)
      .map((p) => this.i18n.msg(p))
      .join(' ');
  }

  /** Creates all the view's games not created yet. */
  createAll(): void {
    if (this.blocking()) return;
    this.createMany(this.pending());
  }

  /** Creates games at once: all of them, or none if one is refused. */
  private createMany(drafts: Draft[]): void {
    const card = this.card();
    if (!card || !drafts.length) return;
    this.busy.set(true);
    this.cardService
      .createGames(
        card,
        drafts.map((draft) => ({
          take: draft.take,
          start: draft.start,
          end: draft.end,
          end_take: draft.endTake,
          name: this.name(draft),
          field_number: draft.field,
          day_number: draft.day,
          game_number: this.numbers().get(draft.key) ?? 0,
          team1: draft.team1,
          team2: draft.team2,
          win_condition: draft.winCondition,
          proposal: draft.proposal,
        })),
      )
      .subscribe({
        next: (games) => {
          this.busy.set(false);
          // The server returns the games in the order they were sent.
          drafts.forEach((draft, i) => {
            if (games[i]) this.update(draft, { game: String(games[i].pk) });
          });
          this.created.update((all) => [...all, ...games]);
          this.message.set({
            text: this.i18n.t('validation.created', { count: games.length }),
            error: false,
          });
          const tournament = this.tournament();
          if (tournament)
            this.tournamentService
              .games(tournament)
              .subscribe((all) => this.games.set(all));
        },
        error: (error) => {
          this.busy.set(false);
          this.message.set({ text: errorDetail(error), error: true });
        },
      });
  }

  /** A card in the list: its name, or its number, and its takes. */
  cardLabel(card: Card | null | undefined): string {
    if (!card) return '';
    const name =
      card.name || this.i18n.t('validation.cardNumber', { pk: card.pk });
    return this.i18n.t('validation.cardChoice', {
      name,
      count: card.takes.length,
    });
  }

  /** Another card of the tournament, chosen in the list. */
  openCard(pk: number): void {
    const url = this.route.snapshot.queryParamMap.get('url');
    void this.router.navigate([], {
      queryParams: { url, card: pk },
      replaceUrl: true,
    });
  }

  private loadCard(pk: number): void {
    const url = this.route.snapshot.queryParamMap.get('url');
    if (url) localStorage.setItem(lastCardKey(url), String(pk));
    this.cardService.get(pk).subscribe({
      next: (card) => {
        this.card.set(card);
        this.drafts.set(
          card.takes.flatMap((take) => draftsOf(take, card.field_number)),
        );
        void this.loadLocal();
      },
      error: (error) =>
        this.message.set({ text: errorDetail(error), error: true }),
    });
  }
}

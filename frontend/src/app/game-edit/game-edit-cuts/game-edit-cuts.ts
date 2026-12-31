import { pairStartScore, readSetScores } from '../scoreboard';
import {
  AfterViewInit,
  ChangeDetectionStrategy,
  Component,
  computed,
  ElementRef,
  HostListener,
  inject,
  Input,
  OnChanges,
  OnDestroy,
  OnInit,
  signal,
  SimpleChanges,
  ViewChild,
} from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { TabsModule } from 'primeng/tabs';
import { ButtonModule } from 'primeng/button';
import { InputTextModule } from 'primeng/inputtext';
import { SelectModule } from 'primeng/select';
import {
  CutsService,
  GamesService,
} from '../../core/services/misc-hateoas-models.service';
import { TournamentService } from '../../core/services/tournament.service';
import {
  Cut,
  CutCurves,
  Game,
  Tournament,
  Video,
  VideoFile,
  VideoFiles,
  VideoQuality,
} from '../../core/models/models';
import { CutDetailComponent } from '../cut-detail/cut-detail';
import { CutTimelineComponent } from '../cut-timeline/cut-timeline';
import { VideoPlayer } from '../video-player/video-player';
import { GameVideoMenuComponent } from '../game-video-menu/game-video-menu';
import { GameEditCutsStateService } from './game-edit-cuts-state';
import { TranslocoPipe } from '@jsverse/transloco';
import { I18nService } from '../../core/i18n/i18n.service';

type CutTemplate = {
  code: string;
  label: string;
};

/**
 * Width of the side panel below which a cut's points and overlays go into
 * tabs rather than side by side.
 */
const COMPACT_PANEL_WIDTH = 1000;

/**
 * Keys that move the rush, in player steps (1.5 s): the home row of a bépo
 * keyboard, from -7.5 s to +7.5 s.
 */
const SEEK_KEYS: Record<string, number> = { a: -5, u: -1, i: 1, e: 5 };

/** True when the key falls in a field where it is written. */
function isTyping(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  return (
    target.isContentEditable ||
    target.closest('input, textarea, select, .p-select') !== null
  );
}

/**
 * File to expose for a game's archive.
 *
 * Recent archives are stored in the `archive` quality, older ones under the
 * preset that made them (`high`). A single entry is enough: it is the same
 * master.
 */
function pickArchiveFile(files: VideoFiles): VideoFile | null {
  const entries = Object.entries(files) as [
    VideoQuality,
    VideoFile | undefined,
  ][];
  const preferred = entries.find(([quality]) => quality === 'archive');
  return (preferred ?? entries[0])?.[1] ?? null;
}

@Component({
  selector: 'app-game-edit-cuts',
  standalone: true,
  providers: [GameEditCutsStateService],

  imports: [
    TranslocoPipe,
    CommonModule,
    FormsModule,
    TabsModule,
    ButtonModule,
    InputTextModule,
    SelectModule,
    CutDetailComponent,
    CutTimelineComponent,
    VideoPlayer,
    GameVideoMenuComponent,
  ],
  templateUrl: './game-edit-cuts.html',
  styleUrl: './game-edit-cuts.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class GameEditCutsComponent
  implements AfterViewInit, OnChanges, OnDestroy, OnInit
{
  @Input() game?: Game | null = null;
  cuts = signal<Cut[]>([]);
  cutsVideos = signal<Record<string, Video>>({});
  proxyGameVideo = signal<Video | null>(null);
  /** The game's archive, only if it is linked and a file exists. */
  archiveGameVideo = signal<Video | null>(null);
  /**
   * Source of the rush player: the proxy's files and the archive's together,
   * so that the archive is one more choice in the quality menu.
   */
  rushVideo = computed<Video | null>(() => {
    const proxy = this.proxyGameVideo();
    const archive = this.archiveGameVideo();
    // The archive is always published again under the `archive` key: an old
    // archive is stored as `high` and would otherwise overwrite the proxy
    // quality of that name.
    const archiveFile = archive ? pickArchiveFile(archive.files) : null;
    const archiveFiles: VideoFiles | null = archiveFile
      ? { archive: archiveFile }
      : null;
    if (!proxy) {
      return archive && archiveFiles
        ? { ...archive, files: archiveFiles }
        : archive;
    }
    if (!archiveFiles) return proxy;
    return {
      ...proxy,
      files: { ...proxy.files, ...archiveFiles },
    };
  });
  private readonly i18n = inject(I18nService);
  cutTemplates = signal<CutTemplate[]>([]);
  newCutName = signal('');
  /** True between the ML proposal request and the cut's creation. */
  mlCutPending = signal(false);
  selectedCutType = signal<string | null>(null);
  loadedFile = signal<File | null>(null);
  renderedFiles = signal<string[]>([]);
  selectedRendered = signal<string | null>(null);
  selectedCutTabIndex = signal(0);

  /** True when the side panel is too narrow for the two-column view. */
  readonly compact = signal(false);

  @ViewChild('proxyVideo') proxyVideo?: ElementRef<HTMLVideoElement>;
  @ViewChild('rushPlayer') rushPlayer?: VideoPlayer;
  @ViewChild('sidePanel', { read: ElementRef })
  sidePanel?: ElementRef<HTMLElement>;
  @ViewChild('rushCard', { read: ElementRef })
  rushCard?: ElementRef<HTMLElement>;
  /** Height of the video card + timeline, which the cuts panel does not exceed. */
  readonly rushCardHeight = signal<number | null>(null);
  protected readonly length = length;
  private state = inject(GameEditCutsStateService);
  rushFrame = this.state.rushFrame;
  renderedFrame = this.state.renderedFrame;
  rushFps = this.state.rushFps;
  rushDurationFrames = this.state.rushDurationFrames;
  activeCutPoints = this.state.activeCutPoints;
  activeCutEvents = this.state.activeCutEvents;
  previewPoints = this.state.previewPoints;
  reviewMarkers = this.state.reviewMarkers;
  activeCutScore = this.state.activeCutScore;
  activePointIndex = this.state.activePointIndex;
  hoveredPointIndex = this.state.hoveredPointIndex;

  /** Rush timecode under the playhead, at the source's real fps. */
  readonly rushTimecode = computed(() => {
    const fps = Math.max(1, Math.round(this.rushFps()));
    const frames = Math.max(0, Math.floor(this.rushFrame()));
    const totalSeconds = Math.floor(frames / fps);
    const pad = (value: number) => value.toString().padStart(2, '0');
    return `${pad(Math.floor(totalSeconds / 3600))}:${pad(
      Math.floor(totalSeconds / 60) % 60,
    )}:${pad(totalSeconds % 60)}:${pad(frames % fps)}`;
  });

  /** The point under the playhead, or no point. */
  readonly pointLabel = computed(() => {
    const index = this.activePointIndex();
    const total = this.activeCutPoints().length;
    if (index === null)
      return this.i18n.t(total ? 'cuts.outsidePoint' : 'cuts.noPoint');
    return this.i18n.t('cuts.pointOf', { index: index + 1, total });
  });
  activeCut = this.state.activeCut;
  /** The model's curves for the open cut, missing for a manual cut. */
  activeCutCurves = signal<CutCurves | null>(null);
  private gameService = inject(GamesService);
  private cutService = inject(CutsService);
  private tournamentService = inject(TournamentService);
  private panelResize?: ResizeObserver;
  private rushCardResize?: ResizeObserver;

  ngOnInit(): void {
    // The cuts, the rendered files and the game's video are loaded by
    // ngOnChanges, which fires before ngOnInit on the first binding of `game`.
    this.loadCutTemplates();
  }

  ngOnChanges(changes: SimpleChanges): void {
    if (changes['game']) {
      this.state.startScore.set(
        pairStartScore(
          readSetScores(this.game?.start_score?.team1),
          readSetScores(this.game?.start_score?.team2),
        ),
      );
      this.loadCuts();
      this.loadRenderedFiles();
      this.loadGameVideo();
    }
  }

  ngAfterViewInit(): void {
    const panel = this.sidePanel?.nativeElement;
    if (!panel || typeof ResizeObserver === 'undefined') return;

    const rushCard = this.rushCard?.nativeElement;
    if (rushCard) {
      this.rushCardResize = new ResizeObserver(() =>
        this.rushCardHeight.set(rushCard.getBoundingClientRect().height),
      );
      this.rushCardResize.observe(rushCard);
    }

    this.panelResize = new ResizeObserver((entries) => {
      const width = entries[0]?.contentRect.width;
      if (width === undefined) return;
      this.compact.set(width <= COMPACT_PANEL_WIDTH);
    });
    this.panelResize.observe(panel);
  }

  ngOnDestroy(): void {
    this.panelResize?.disconnect();
    this.rushCardResize?.disconnect();
  }

  onGenerateCut(): void {
    if (!this.game) return;
    const selectedType = this.selectedCutType();
    const template = this.cutTemplates().find(
      (item) => item.code === selectedType,
    );
    if (!template) return;
    if (template.code === 'XML' && !this.loadedFile()) {
      console.error('Fichier XML manquant.');
      return;
    }
    if (template.code === 'OTIO' && !this.loadedFile()) {
      console.error('Fichier OTIO json manquant.');
      return;
    }
    if (template.code === 'VID' && !this.selectedRendered()) {
      console.error('Source rendered manquante.');
      return;
    }
    const name = this.newCutName().trim() || template.label;
    if (template.code === 'ML') {
      this.onProposeMlCut(name);
      return;
    }
    const payload = {
      name,
      slug: this.slugify(name),
      type_cut: template.code,
    };
    this.gameService.create_cut(this.game, payload).subscribe({
      next: (cut) => {
        this.cuts.set([...this.cuts(), cut]);
        this.newCutName.set('');
        const file = this.loadedFile();
        if (template.code === 'OTIO' && file) {
          this.cutService.gen_from_file(cut, file).subscribe({
            next: (updated) => {
              this.cuts.set(
                this.cuts().map((item) =>
                  item.pk === updated.pk ? updated : item,
                ),
              );
              this.loadedFile.set(null);
            },
            error: (e) => console.error('Uploading the OTIO json failed', e),
          });
        } else if (template.code === 'VID') {
          const filename = this.selectedRendered();
          if (!filename) return;
          this.cutService.gen_from_rendered(cut, { filename }).subscribe({
            next: (updated) => {
              this.cuts.set(
                this.cuts().map((item) =>
                  item.pk === updated.pk ? updated : item,
                ),
              );
              this.selectedRendered.set(null);
            },
            error: (e) => console.error('Cut from rendered failed', e),
          });
        }
      },
      error: (e) => console.error('Creating the cut failed', e),
    });
  }

  /**
   * Asks the model for a cut proposal.
   *
   * The cut comes back empty and its tab opens at once: the model runs in
   * the render queue and may take a few minutes, the time to extract the
   * audio the first time -- from the archive, or from the rushes when the
   * game has none yet.
   */
  onProposeMlCut(name: string): void {
    if (!this.game) return;
    this.mlCutPending.set(true);
    this.gameService.ml_cut(this.game, { name }).subscribe({
      next: (response) => {
        this.mlCutPending.set(false);
        this.cuts.set([...this.cuts(), response.cut]);
        this.selectedCutTabIndex.set(this.cuts().length - 1);
        this.newCutName.set('');
      },
      error: (e) => {
        this.mlCutPending.set(false);
        console.error('Asking for an ML proposal failed', e);
      },
    });
  }

  onFileSelected(event: Event): void {
    const input = event.target as HTMLInputElement | null;
    const file = input?.files?.[0] ?? null;
    this.loadedFile.set(file);
  }

  onDeleteCut(cut: Cut, event?: MouseEvent): void {
    event?.stopPropagation();
    if (!this.game) return;
    const label = cut.name ?? cut.slug ?? this.i18n.t('cuts.thisCut');
    if (!confirm(this.i18n.t('cuts.confirmDelete', { label }))) return;

    this.cutService.delete(cut).subscribe({
      next: () => {
        const nextCuts = this.cuts().filter((item) => item.pk !== cut.pk);
        this.cuts.set(nextCuts);

        if (this.selectedCutTabIndex() >= nextCuts.length) {
          this.selectedCutTabIndex.set(Math.max(0, nextCuts.length - 1));
        }
      },
      error: (e) => console.error('Deleting the cut failed', e),
    });
  }

  /**
   * Moves the rush with the keyboard, while the mouse is over the video or
   * the list of points: elsewhere, these letters stay letters.
   */
  @HostListener('document:keydown', ['$event'])
  onSeekKey(event: KeyboardEvent): void {
    const steps = SEEK_KEYS[event.key.toLowerCase()];
    if (steps === undefined || event.defaultPrevented) return;
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    if (isTyping(event.target)) return;
    const hovered = [this.rushCard, this.sidePanel].some((ref) =>
      ref?.nativeElement.matches(':hover'),
    );
    if (!hovered || !this.rushPlayer) return;
    event.preventDefault();
    this.rushPlayer.seekBy(steps);
  }

  onSeekRush(frame: number): void {
    this.rushFrame.set(frame);
    this.rushPlayer?.goToFrame(frame);
  }

  onSelectedCutTabChange(index: number): void {
    this.selectedCutTabIndex.set(index);
    // The new tab's detail will publish its points again; meanwhile, an
    // empty timeline is better than the sections of the tab just left.
    this.activeCutPoints.set([]);
    this.activeCutEvents.set([]);
    this.hoveredPointIndex.set(null);
    // L'apercu et les reperes appartiennent a l'onglet qu'on quitte.
    this.previewPoints.set([]);
    this.reviewMarkers.set([]);
    const cut = this.cuts()[index] ?? null;
    this.activeCut.set(cut);
    this.loadActiveCurves(cut);
  }

  private loadGameVideo(): void {
    const game = this.game;
    this.proxyGameVideo.set(null);
    this.archiveGameVideo.set(null);
    if (!game) return;

    this.gameService.proxy_video(game).subscribe({
      next: (video: Video) => {
        this.proxyGameVideo.set(video);
      },
      error: (error) => {
        console.error('Error loading game video:', error);
      },
    });
    this.loadArchiveVideo(game);
  }

  /**
   * Loads the game's archive if the API exposes it.
   *
   * An archive Video may exist without a rendered file (the relation is
   * created as soon as the render is queued): without a file there is
   * nothing to read, so the archive source stays unavailable.
   */
  private loadArchiveVideo(game: Game): void {
    if (!game._links?.archive_video) return;
    this.gameService.archive_video(game).subscribe({
      next: (video: Video) => {
        if (!Object.keys(video?.files ?? {}).length) return;
        this.archiveGameVideo.set(video);
      },
      error: (e) => console.error('Loading the game archive failed', e),
    });
  }

  private loadCuts(): void {
    if (!this.game) return;
    this.gameService.cuts(this.game).subscribe({
      next: (cuts: Cut[]) => {
        this.cuts.set(cuts);
        this.cuts().forEach((v) => this.loadCutVideo(v));
        const nextIndex =
          this.selectedCutTabIndex() >= cuts.length
            ? Math.max(0, cuts.length - 1)
            : this.selectedCutTabIndex();

        this.selectedCutTabIndex.set(nextIndex);
        const active = cuts[nextIndex] ?? null;
        this.activeCut.set(active);
        this.loadActiveCurves(active);
      },
      error: (e) => console.error('Loading the cuts failed', e),
    });
  }
  /**
   * Loads the curves of the open cut, if it carries some.
   *
   * One request per opened tab rather than loading all the cuts: a manual
   * cut has nothing to load, and only the one looked at is drawn.
   */
  private loadActiveCurves(cut: Cut | null): void {
    this.activeCutCurves.set(null);
    if (!cut?.has_curves) return;

    this.cutService.curves(cut).subscribe({
      next: (curves) => {
        // L'onglet a pu changer pendant la requete.
        if (this.activeCut()?.pk === cut.pk) this.activeCutCurves.set(curves);
      },
      error: (e) => console.error('Loading the curves failed', e),
    });
  }

  private loadCutVideo(cut: Cut): void {
    this.cutService.rendered_video(cut).subscribe({
      next: (video: Video) => {
        const next1 = { ...this.cutsVideos() };
        next1[cut.pk] = video;
        this.cutsVideos.set(next1);
      },
      error: (e) => {
        console.error(`No rendered_video for cut ${cut.pk}`, e);
      },
    });
  }

  private loadCutTemplates(): void {
    this.cutService.cut_types().subscribe({
      next: (templates) => {
        this.cutTemplates.set(templates);
        if (!this.selectedCutType() && templates.length) {
          this.selectedCutType.set(templates[0].code);
        }
      },
      error: (e) => console.error('Loading the cut templates failed', e),
    });
  }

  private loadRenderedFiles(): void {
    if (!this.game) return;
    const embedded = this.game._embedded;
    const embeddedTournament = embedded?.['tournament'] as
      | Tournament
      | undefined;
    const tournamentLink = this.game._links?.tournament?.href;
    if (embeddedTournament?._links?.self) {
      this.tournamentService.rendered(embeddedTournament, true).subscribe({
        next: (files) => this.renderedFiles.set(files),
        error: (e) => console.error('Loading the rendered files failed', e),
      });
      return;
    }
    if (!tournamentLink) return;
    this.tournamentService.get(tournamentLink).subscribe({
      next: (tournament) => {
        if (!tournament) return;
        this.tournamentService.rendered(tournament, true).subscribe({
          next: (files) => this.renderedFiles.set(files),
          error: (e) => console.error('Loading the rendered files failed', e),
        });
      },
      error: (e) => console.error('Loading the tournament failed', e),
    });
  }

  private slugify(value: string): string {
    return value
      .normalize('NFD')
      .replace(/[\u0300-\u036f]/g, '')
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '');
  }
}

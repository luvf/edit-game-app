// TypeScript
import {
  Component,
  computed,
  inject,
  OnDestroy,
  OnInit,
  signal,
  viewChild,
} from '@angular/core';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { of } from 'rxjs';

import { FormsModule } from '@angular/forms';
import { TableModule } from 'primeng/table';
import { SelectModule } from 'primeng/select';
import { Popover, PopoverModule } from 'primeng/popover';
import { Tournament, VideoMetadata, Yt_Video } from '../core/models/models';
import { TournamentService } from '../core/services/tournament.service';
import { NavService } from '../core/services/nav.service';
import { GameRendersComponent, renderRank } from '../game-files/game-files';
import { YtStatus, ytStatus } from '../core/yt-status';
import { YoutubeVideosService } from '../core/services/youtube-videos.service';
import { YoutubeQuotaService } from '../core/services/youtube-quota.service';
import { RowLinkDirective } from '../core/row-link.directive';
import { TranslocoPipe } from '@jsverse/transloco';
import { I18nService } from '../core/i18n/i18n.service';
import { AppDatePipe } from '../core/i18n/locale.pipes';

/** Which thumbnails the page shows, by their game's render. */
export type RenderFilter = 'rendered' | 'all' | 'none';

/** The filters, with the translation key of their label. */
export const RENDER_FILTERS: { value: RenderFilter; label: string }[] = [
  { value: 'rendered', label: 'thumbs.filterRendered' },
  { value: 'none', label: 'thumbs.filterNone' },
  { value: 'all', label: 'filters.allF' },
];

/**
 * Is this thumbnail kept? `source_quality` says whether a high or YouTube
 * render is on disk: only those have a picture to choose.
 */
export function keepByRender(
  video: Pick<VideoMetadata, 'source_quality'>,
  filter: RenderFilter,
): boolean {
  if (filter === 'all') return true;
  return (filter === 'rendered') === Boolean(video.source_quality);
}

/** A YouTube description, cut into what it shows: the header, the links, the chapters. */
export interface DescriptionParts {
  lines: string[];
  links: string[];
  chapters: { time: string; label: string }[];
}

const CHAPTER = /^(\d{1,2}:\d{2}(?::\d{2})?)\s+(.*)$/;

/** Sorts each line of the description: chapter (`00:16 Point 2`), link, or text. */
export function splitDescription(
  text: string | null | undefined,
): DescriptionParts {
  const parts: DescriptionParts = { lines: [], links: [], chapters: [] };
  for (const raw of (text ?? '').split('\n')) {
    const line = raw.trim();
    if (!line) continue;
    const chapter = CHAPTER.exec(line);
    if (chapter) parts.chapters.push({ time: chapter[1], label: chapter[2] });
    else if (/^https?:\/\//.test(line)) parts.links.push(line);
    else parts.lines.push(line);
  }
  return parts;
}

/** Sorts the column: scheduled by date, then the others by state. */
function statusSortKey(status: YtStatus | undefined): string {
  if (!status) return '';
  return status.date
    ? `${status.label} ${status.date.toISOString()}`
    : status.label;
}

/**
 * What the YouTube column shows of a thumbnail: the state of its target
 * video, and its linked videos when there are several (a duplicate).
 */
export function youtubeColumn(
  video: Pick<VideoMetadata, 'yt_videos' | 'yt_target'>,
  /** Translates a key; the key itself by default. */
  t: (key: string) => string = (key) => key,
): {
  ytStatus: YtStatus | null;
  statusLabel: string;
  ytCount: number;
  ytOptions: { label: string; value: number }[];
} {
  const linked = video.yt_videos ?? [];
  const target = linked.find((yt) => yt.pk === video.yt_target) ?? null;
  const status = target ? ytStatus(target) : null;
  return {
    ytStatus: status,
    statusLabel: statusSortKey(status ?? undefined),
    ytCount: linked.length,
    ytOptions: linked.map((yt) => ({
      label: `${yt.channel} · ${t(ytStatus(yt).label)} · ${yt.title}`,
      value: yt.pk,
    })),
  };
}

/**
 * Lists games (VideoMetadata) for a given Tournament and displays related info.
 *
 * Responsibilities:
 * - Read the tournament self URL from query params and load the tournament.
 * - Fetch related videos and resolve team names, status, and miniature images.
 * - Navigate to the single-game editor view on selection.
 */
@Component({
  styleUrl: './tournament-games-view.css',
  selector: 'app-tournament-games-view',
  imports: [
    TranslocoPipe,
    AppDatePipe,
    RowLinkDirective,
    RouterLink,
    FormsModule,
    TableModule,
    SelectModule,
    PopoverModule,
    GameRendersComponent,
  ],
  templateUrl: './tournament-games-view.html',
})
export class TournamentGamesViewComponent implements OnInit, OnDestroy {
  videos = signal<VideoMetadata[]>([]);
  tournament = signal<Tournament | null>(null);
  /** By default, those whose picture can be chosen: with a render. */
  readonly renderFilter = signal<RenderFilter>('rendered');
  private readonly i18n = inject(I18nService);
  readonly renderFilters = computed(() =>
    RENDER_FILTERS.map((f) => ({ ...f, label: this.i18n.t(f.label) })),
  );
  /** The thumbnails the filter keeps, with what the table sorts. */
  readonly rows = computed(() =>
    this.videos()
      .filter((video) => keepByRender(video, this.renderFilter()))
      .map((video) => ({
        ...video,
        team1Name: video.team1_name ?? '',
        team2Name: video.team2_name ?? '',
        teamsLabel: `${video.team1_name ?? ''} vs ${video.team2_name ?? ''}`,
        ...youtubeColumn(video, (key) => this.i18n.t(key)),
        renderRank: renderRank(video.renders),
      })),
  );
  /** « Update YouTube » is running: it reads the whole channel. */
  readonly youtubeUpdating = signal(false);
  /** The description shown on hover, formatted. */
  readonly hovered = signal<DescriptionParts | null>(null);
  private readonly descriptionCard =
    viewChild.required<Popover>('descriptionCard');

  showDescription(event: MouseEvent, description: string): void {
    const parts = splitDescription(description);
    if (!parts.lines.length && !parts.links.length && !parts.chapters.length) {
      return;
    }
    this.hovered.set(parts);
    this.descriptionCard().show(event, event.currentTarget);
  }

  hideDescription(): void {
    this.descriptionCard().hide();
  }

  private route = inject(ActivatedRoute);
  private tournamentService = inject(TournamentService);
  private navService = inject(NavService);
  private youtubeVideos = inject(YoutubeVideosService);
  private quota = inject(YoutubeQuotaService);

  /** Chooses the YouTube video the publication of this thumbnail updates. */
  onTarget(video: VideoMetadata, ytPk: number): void {
    this.youtubeVideos.setTarget(video.pk, ytPk).subscribe({
      next: () => {
        const tournament = this.tournament();
        if (tournament) this.tournament_loaded(tournament);
      },
      error: (e) => console.error('Choosing the target video failed', e),
    });
  }

  /**
   * Initializes by reading the tournament URL and loading its videos.
   * Includes basic error handling for both tournament and videos fetch.
   */
  ngOnInit(): void {
    this.quota.load();
    const tournament_url = this.route.snapshot.queryParamMap.get('url');
    if (!tournament_url) return;

    // Load the tournament, then its videos (with error handling)
    this.tournamentService.get(tournament_url).subscribe({
      next: (current_tournament: Tournament | null) => {
        if (!current_tournament) return;
        this.tournament.set(current_tournament);
        this.updateNav(tournament_url);
        this.tournament_loaded(current_tournament);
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

  onRenderFilter(filter: RenderFilter): void {
    this.renderFilter.set(filter);
  }

  /** How many thumbnails the page hides, with the current filter. */
  hiddenCount(): number {
    return this.videos().length - this.rows().length;
  }

  /**
   * Triggers the 'sync_videos' action on this tournament.
   *
   */
  onSyncVideos(): void {
    const tournament = this.tournament();
    if (!tournament) return;
    this.tournamentService.syncVideos(tournament, {}).subscribe({
      next: () => {},
      error: (e) => {
        console.error('sync_videos failed', e);
      },
    });
  }

  /**
   * Triggers the 'youtube_update' action on this tournament.
   *
   */
  onYoutubeUpdate(): void {
    const tournament = this.tournament();
    if (!tournament) return;
    this.youtubeUpdating.set(true);
    this.tournamentService.youtubeUpdate(tournament, {}).subscribe({
      next: () => {
        this.youtubeUpdating.set(false);
        this.quota.load();
        // The states and scheduled dates just changed.
        this.tournament_loaded(tournament);
      },
      error: (e) => {
        this.youtubeUpdating.set(false);
        this.quota.load();
        console.error('youtube_update failed', e);
      },
    });
  }

  /*
   * loads viedos datas after the tournaent is loaded
   *
   * @param tournament - The tournament to load videos for.
   * */
  private tournament_loaded(tournament: Tournament): void {
    this.tournamentService.video_metadatas(tournament, true).subscribe({
      next: (videos: VideoMetadata[]) => {
        // The teams and the thumbnail come with the list.
        this.videos.set(videos);
      },

      error: (e) => {
        console.error('Loading the videos failed', e);
        return of([] as VideoMetadata[]);
      },
    });
  }

  private updateNav(tournamentUrl: string): void {
    this.navService.setTournament(this.tournament()?.name, tournamentUrl);

    this.navService.setActions([
      {
        labelKey: 'tournaments.syncVideos',
        onClick: () => this.onSyncVideos(),
      },
      {
        labelKey: 'tournaments.updateYoutube',
        onClick: () => this.onYoutubeUpdate(),
        title: () => this.quota.hint('refresh'),
      },
    ]);
  }
}

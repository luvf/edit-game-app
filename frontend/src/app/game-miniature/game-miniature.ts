import { CanDirective } from '../core/auth/can.directive';
import {
  Component,
  computed,
  inject,
  OnDestroy,
  OnInit,
  signal,
} from '@angular/core';
import { CommonModule } from '@angular/common';
import {
  FormBuilder,
  FormGroup,
  ReactiveFormsModule,
  Validators,
} from '@angular/forms';
import { ActivatedRoute, Router } from '@angular/router';
import {
  MetaFieldsComponent,
  YtVideoChoice,
} from './meta-fields-components/meta-fields-components';
import { MiniatureBuilder } from './miniature-builder/miniature-builder';
import { ButtonModule } from 'primeng/button';
import { VideoMetadata } from '../core/models/models';
import { VideoMetadataService } from '../core/services/video-metadata.service';
import { NavService } from '../core/services/nav.service';
import {
  YoutubeVideosService,
  YtVideoRow,
} from '../core/services/youtube-videos.service';
import { YoutubeQuotaService } from '../core/services/youtube-quota.service';
import { TranslocoPipe } from '@jsverse/transloco';
import { I18nService } from '../core/i18n/i18n.service';

/**
 * Container view for editing a single VideoMetadata resource.
 *
 * Responsibilities:
 * - Load a VideoMetadata by HATEOAS self URL (from query param `url`).
 * - Display and update meta fields (title, description, publication date).
 * - Delegate miniature generation to the MiniatureBuilder child component.
 * - Invoke backend actions like publishing or resetting description.
 */
/**
 * The publication date field is in local time (`2026-10-03T18:00`), without
 * a time zone: sent as it is, the server (in UTC) would read it as 18:00 UTC,
 * and each save would shift the time. It is sent in UTC.
 */
export function localToIso(
  value: string | null | undefined,
): string | undefined {
  if (!value) return undefined;
  const date = new Date(value);
  return isNaN(date.getTime()) ? undefined : date.toISOString();
}

@Component({
  selector: 'app-game-miniature',
  standalone: true,
  imports: [
    CanDirective,
    TranslocoPipe,
    CommonModule,
    ReactiveFormsModule,
    MetaFieldsComponent,
    MiniatureBuilder,
    ButtonModule,
  ],
  templateUrl: './game-miniature.html',
  styleUrl: './game-miniature.css',
})
export class GameMiniatureComponent implements OnInit, OnDestroy {
  /**
   * HATEOAS parameter: self URL-backed VideoMetadata resource.
   */
  videoMetadata = signal<VideoMetadata | null>(null);
  /** All the channel's videos, for the add menu. */
  private readonly ytRows = signal<YtVideoRow[]>([]);
  private readonly i18n = inject(I18nService);
  readonly linkedVideos = computed(() => this.videoMetadata()?.yt_videos ?? []);
  readonly targetPk = computed(() => this.videoMetadata()?.yt_target ?? null);
  readonly addChoices = computed<YtVideoChoice[]>(() => {
    const linked = new Set(this.linkedVideos().map((video) => video.pk));
    return this.ytRows()
      .filter((row) => !linked.has(row.pk))
      .map((row) => ({
        label:
          `${row.title} · ${row.channel_name}` +
          (row.linked_video !== null
            ? ' · ' + this.i18n.t('miniature.linkedElsewhere')
            : ''),
        value: row.pk,
      }));
  });

  /**
   * Reactive form holding editable fields of VideoMetadata.
   *
   * Notes:
   * - team1/team2 are stored as rel hrefs when present.
   * - timeSeconds is the position in the published render, in seconds, as
   *   the frame picker reports it; null until one is chosen.
   */
  private route = inject(ActivatedRoute);
  private router = inject(Router);
  private videoMetadataService = inject(VideoMetadataService);
  private youtubeVideos = inject(YoutubeVideosService);
  protected readonly quota = inject(YoutubeQuotaService);
  private formBuilder = inject(FormBuilder);
  videoMetadataForm: FormGroup = this.formBuilder.group({
    miniatureBuilder: this.formBuilder.group({
      team1: ['', [Validators.required]],
      team2: ['', [Validators.required]],
      timeSeconds: [null as number | null, [Validators.min(0)]],
      viewport: this.formBuilder.group({
        miniature_x_offset: [
          0,
          [Validators.required, Validators.min(0), Validators.max(1)],
        ],
        miniature_y_offset: [
          0,
          [Validators.required, Validators.min(0), Validators.max(1)],
        ],
        miniature_zoom: [
          1,
          [Validators.required, Validators.min(1), Validators.max(5)],
        ],
      }),
    }),
    meta_fields: this.formBuilder.group({
      description: ['', [Validators.required]],
      video_name: ['', [Validators.required]],
      publication_date: ['', [Validators.required]],
    }),
  });
  private navService = inject(NavService);

  ngOnDestroy(): void {
    this.navService.clear();
  }

  /**
   * Reads the query param `url`, then loads the VideoMetadata from the API.
   */
  ngOnInit(): void {
    this.route.queryParamMap.subscribe((params) => {
      const url = params.get('url');
      if (!url) return;
      this.loadVideoMetadata(url);
    });
  }

  /**
   * Makes the title and the description again, whatever they say: the server
   * writes them, then the form takes them.
   */
  onResetDescription() {
    const vidMetadata = this.videoMetadata();
    if (!vidMetadata) return;
    this.videoMetadataService.reset_title_description(vidMetadata).subscribe({
      next: (vm) => {
        this.videoMetadata.set(vm);
        // The form shows the new texts, whatever was typed in it: only these
        // two fields, the rest of the page is left as it is.
        this.videoMetadataForm.patchValue({
          meta_fields: {
            description: vm.description ?? '',
            video_name: vm.video_name ?? '',
          },
        });
      },
      error: (e) => console.log(this.stringifyError(e)),
    });
  }

  /**
   * Publishes description and miniature via backend actions.
   */
  onPublish() {
    const vidMetadata = this.videoMetadata();
    if (!vidMetadata) return;

    this.videoMetadataService.upload_description(vidMetadata).subscribe({
      next: () => this.quota.load(),
      error: (e) => {
        this.quota.load();
        console.log(this.stringifyError(e));
      },
    });
    this.videoMetadataService.upload_miniature(vidMetadata).subscribe({
      next: () => this.quota.load(),
      error: (e) => {
        this.quota.load();
        console.log(this.stringifyError(e));
      },
    });
  }

  /**
   * Triggers miniature generation by invoking the backend with the current form payload.
   * Updates local VideoMetadata on success.
   */
  onGenerateClick() {
    const miniatureBuilder =
      this.videoMetadataForm.get('miniatureBuilder')?.value;
    const viewport = this.videoMetadataForm.get([
      'miniatureBuilder',
      'viewport',
    ])?.value;
    if (!miniatureBuilder || !viewport) return;

    const payload = {
      team1: miniatureBuilder.team1,
      team2: miniatureBuilder.team2,
      miniature_x_offset: Number(viewport.miniature_x_offset ?? 0),
      miniature_y_offset: Number(viewport.miniature_y_offset ?? 0),
      miniature_zoom: Number(viewport.miniature_zoom ?? 1),
      ...(miniatureBuilder.timeSeconds === null
        ? {}
        : { time_seconds: Number(miniatureBuilder.timeSeconds) }),
    };

    const vm = this.videoMetadata();
    if (!vm) {
      console.warn('VideoMetadata unavailable, generation cancelled.');
      return;
    }

    this.videoMetadataService.generate_miniature(vm, payload).subscribe({
      next: (videoMetadata) => {
        this.videoMetadata.set(videoMetadata);
        this.patchForm(videoMetadata);
      },
      error: (e) => {
        console.error('generate_miniature failed', e);
      },
    });
  }

  /**
   * Persists editable fields to the backend using PATCH.
   */
  onSave() {
    const vidMetadata = this.videoMetadata();
    if (!vidMetadata) return;

    const payload = this.buildVmPayload();
    this.videoMetadataService.update(vidMetadata, payload).subscribe({
      next: () => {},
      error: (e) => console.log(this.stringifyError(e)),
    });
  }

  /** Makes this linked video the publication target; the choice is kept. */
  onTargetChosen(ytPk: number): void {
    const vm = this.videoMetadata();
    if (!vm) return;
    this.youtubeVideos.setTarget(vm.pk, ytPk).subscribe({
      next: () => this.reloadYoutubeLinks(),
      error: (e) => console.log(this.stringifyError(e)),
    });
  }

  /** Unlinks a YouTube video from the thumbnail; the others stay linked. */
  onVideoUnlinked(ytPk: number): void {
    this.youtubeVideos.unlink(ytPk).subscribe({
      next: () => this.reloadYoutubeLinks(),
      error: (e) => console.log(this.stringifyError(e)),
    });
  }

  /** Links one more YouTube video to the thumbnail. */
  onVideoAdded(ytPk: number): void {
    const vm = this.videoMetadata();
    if (!vm) return;
    this.youtubeVideos.linkTo(ytPk, vm.pk).subscribe({
      next: () => this.reloadYoutubeLinks(),
      error: (e) => console.log(this.stringifyError(e)),
    });
  }

  /**
   * Navigates back to the tournament games view using the tournament rel.
   */
  onBackTournament(): void {
    const vidMetadata = this.videoMetadata();
    if (!vidMetadata?._links?.tournament?.href) return;
    this.router.navigate(['/tournament/games'], {
      queryParams: { url: vidMetadata._links.tournament.href },
    });
  }

  /**
   * Fetches VideoMetadata by URL and initializes all the form fields, making
   * sure the displayed names can be resolved.
   */
  private loadVideoMetadata(url: string) {
    this.videoMetadataService.get(url).subscribe({
      next: (vm: VideoMetadata) => {
        // Initialize ALL form fields with values from VideoMetadata
        this.videoMetadata.set(vm);
        this.patchForm(vm);
        this.updateNav(vm);
        this.loadYtChoices();
        this.quota.load();
      },
      error: (e) => console.log(this.stringifyError(e)),
    });
  }

  /**
   * The videos that can also be linked: all the channel's, except those
   * already linked; a video linked to another thumbnail says so.
   */
  private loadYtChoices(): void {
    this.youtubeVideos.overview().subscribe({
      next: (rows) => this.ytRows.set(rows),
      error: (e) => console.log(this.stringifyError(e)),
    });
  }

  /**
   * Reads the linked videos, their target and the publication date again,
   * which a scheduled target replaces: the rest of the form is not touched.
   */
  private reloadYoutubeLinks(): void {
    const url = this.videoMetadata()?._links?.self?.href;
    if (!url) return;
    this.videoMetadataService.get(url).subscribe({
      next: (vm) => {
        this.videoMetadata.set(vm);
        this.videoMetadataForm.patchValue({
          meta_fields: {
            publication_date: vm.publication_date
              ? this.toDatetimeLocal(vm.publication_date)
              : '',
          },
        });
        this.loadYtChoices();
      },
      error: (e) => console.log(this.stringifyError(e)),
    });
  }

  private patchForm(vm: VideoMetadata) {
    this.videoMetadataForm.patchValue({
      miniatureBuilder: {
        team1: vm._links?.team1?.href ?? '',
        team2: vm._links?.team2?.href ?? '',
        timeSeconds: vm.time_seconds,
        viewport: {
          miniature_x_offset: vm.miniature_x_offset ?? 0,
          miniature_y_offset: vm.miniature_y_offset ?? 0,
          miniature_zoom: vm.miniature_zoom ?? 1,
        },
      },
      meta_fields: {
        description: vm.description ?? '',
        video_name: vm.video_name ?? '',
        publication_date: vm?.publication_date
          ? this.toDatetimeLocal(vm.publication_date)
          : '',
      },
    });
  }

  private updateNav(vm: VideoMetadata) {
    const tournamentUrl = vm._links?.tournament?.href;
    if (!tournamentUrl) {
      this.navService.clear();
      return;
    }
    const embedded = vm._embedded;
    const tournament = embedded?.['tournament'] as
      | { name?: string }
      | undefined;
    const tournamentName = tournament?.name;
    this.navService.setLinks([
      {
        label: tournamentName,
        labelKey: tournamentName ? undefined : 'nav.tournament',
        routerLink: ['/tournament/games'],
        queryParams: { url: tournamentUrl },
      },
    ]);
  }

  /**
   * Converts an ISO (UTC/Z or offset) string to a value compatible with
   * <input type="datetime-local">, e.g., "2025-08-28T14:30".
   *
   * @param iso - ISO 8601 date-time string.
   * @returns Local datetime string without seconds.
   */
  private toDatetimeLocal(iso: string): string {
    const d = new Date(iso);
    if (isNaN(d.getTime())) return '';
    const pad = (n: number) => n.toString().padStart(2, '0');
    const yyyy = d.getFullYear();
    const mm = pad(d.getMonth() + 1);
    const dd = pad(d.getDate());
    const hh = pad(d.getHours());
    const mi = pad(d.getMinutes());
    return `${yyyy}-${mm}-${dd}T${hh}:${mi}`;
  }

  /**
   * Builds a partial VideoMetadata payload for updates.
   */
  private buildVmPayload(): Partial<VideoMetadata> {
    const metadataForm = this.videoMetadataForm.value;
    console.log('payload_value', metadataForm);
    return {
      //team1: v.team1 ?? undefined,
      //team2: v.team2 ?? undefined,
      //tc: v.timeCode ?? undefined,
      description: metadataForm.meta_fields.description ?? undefined,
      video_name: metadataForm.meta_fields.video_name ?? undefined,
      publication_date: localToIso(metadataForm.meta_fields.publication_date),
    } as Partial<VideoMetadata>;
  }

  /**
   * Converts various error shapes to a human-readable string.
   */
  private stringifyError(e: unknown): string {
    if (!e) return 'Unknown error';
    if (typeof e === 'string') return e;
    if (e instanceof Error) return e.message;
    try {
      return JSON.stringify(e);
    } catch {
      return String(e);
    }
  }
}

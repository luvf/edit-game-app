import { ActivatedRoute } from '@angular/router';
import { CanDirective } from '../core/auth/can.directive';
import { WheelToTableDirective } from '../core/directives/wheel-to-table';
import {
  Component,
  computed,
  inject,
  OnInit,
  signal,
  viewChild,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { forkJoin } from 'rxjs';
import { TableModule } from 'primeng/table';
import { ButtonModule } from 'primeng/button';
import { InputTextModule } from 'primeng/inputtext';
import { SelectModule } from 'primeng/select';
import { ListboxModule } from 'primeng/listbox';
import { Popover, PopoverModule } from 'primeng/popover';
import {
  LinkChoice,
  YoutubeVideosService,
  YtChannel,
  YtVideoRow,
} from '../core/services/youtube-videos.service';
import { YoutubeQuotaService } from '../core/services/youtube-quota.service';
import { ytStatus } from '../core/yt-status';
import { TranslocoPipe } from '@jsverse/transloco';
import { I18nService, Msg } from '../core/i18n/i18n.service';
import { MsgPipe } from '../core/i18n/msg.pipe';
import { AppDatePipe } from '../core/i18n/locale.pipes';

/** Which videos the page shows, by their link. */
export type LinkFilter =
  | 'all'
  | 'unlinked'
  | 'suggested'
  | 'linked'
  | 'duplicates';

export const LINK_FILTERS: { value: LinkFilter; label: string }[] = [
  { value: 'all', label: 'filters.allF' },
  { value: 'unlinked', label: 'yt.link.unlinked' },
  { value: 'suggested', label: 'yt.link.suggested' },
  { value: 'linked', label: 'yt.link.linked' },
  { value: 'duplicates', label: 'yt.link.duplicates' },
];

/** Which videos the page shows, by their type. */
export type KindFilter = 'videos' | 'shorts' | 'missing' | 'all';

export const KIND_FILTERS: { value: KindFilter; label: string }[] = [
  { value: 'videos', label: 'yt.kind.videos' },
  { value: 'shorts', label: 'yt.kind.shorts' },
  { value: 'missing', label: 'yt.kind.missing' },
  { value: 'all', label: 'filters.allF' },
];

/** Is this video kept with this type filter? */
export function keepByKind(
  video: Pick<YtVideoRow, 'is_short' | 'missing'>,
  filter: KindFilter,
): boolean {
  switch (filter) {
    case 'videos':
      return !video.is_short && !video.missing;
    case 'shorts':
      return video.is_short && !video.missing;
    case 'missing':
      return video.missing;
    default:
      return true;
  }
}

/**
 * Does deletion ask for confirmation? Not for a video YouTube no longer has
 * and whose removal loses no link: free, or a duplicate on its thumbnail
 * (another video stays on it).
 */
export function deleteNeedsConfirm(
  video: Pick<YtVideoRow, 'missing' | 'linked_video' | 'shared'>,
): boolean {
  if (!video.missing) return true;
  return video.linked_video !== null && video.shared <= 1;
}

/** Une duree en secondes, lisible : `1:02:03`, `4:05`. */
export function formatDuration(seconds: number | null): string {
  if (seconds === null || seconds === undefined) return '';
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = String(seconds % 60).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${s}` : `${m}:${s}`;
}

/** Is this video kept with this filter? */
export function keepByLink(
  video: Pick<YtVideoRow, 'linked_video' | 'suggestion' | 'shared'>,
  filter: LinkFilter,
): boolean {
  switch (filter) {
    case 'duplicates':
      return video.linked_video !== null && video.shared > 1;
    case 'unlinked':
      return video.linked_video === null;
    case 'suggested':
      return video.linked_video === null && video.suggestion !== null;
    case 'linked':
      return video.linked_video !== null;
    default:
      return true;
  }
}

/** The menu's choices, by tournament: the newest tournament first. */
export function groupChoices(
  choices: LinkChoice[],
  noTournament = 'Sans tournoi',
): { label: string; items: { label: string; value: number }[] }[] {
  const groups = new Map<string, { label: string; value: number }[]>();
  for (const choice of choices) {
    const tournament = choice.tournament || noTournament;
    const label = choice.video_name
      ? `${choice.name} — ${choice.video_name}`
      : choice.name;
    if (!groups.has(tournament)) groups.set(tournament, []);
    groups.get(tournament)!.push({ label, value: choice.pk });
  }
  return [...groups].map(([label, items]) => ({ label, items }));
}

/**
 * La hauteur d'une ligne, en px : la miniature et ses marges. Le defilement
 * virtuel place les lignes en la supposant, la ligne l'impose.
 */
export const YT_ROW_HEIGHT = 84;

/** What the hover of the link button says. */
export function linkTitle(
  video: Pick<YtVideoRow, 'linked_video' | 'linked_name' | 'linked_tournament'>,
  t: (key: string) => string = (key) => key,
): string {
  if (video.linked_video === null) return t('yt.linkToThumbnail');
  const name = video.linked_name || t('thumbs.thumbnail');
  return video.linked_tournament
    ? `${name} — ${video.linked_tournament}`
    : name;
}

/** What the hover of the duplicate warning says. */
export function duplicateTitle(
  video: Pick<YtVideoRow, 'shared' | 'is_target'>,
): Msg {
  return {
    key: video.is_target ? 'yt.duplicateTarget' : 'yt.duplicateOther',
    params: { count: video.shared },
  };
}

/**
 * The YouTube channel's videos, to link them to their VideoMetadata: it is
 * through it that the description, the thumbnail and the schedule go from
 * here to YouTube.
 */
@Component({
  selector: 'app-youtube-videos',
  imports: [
    CanDirective,
    WheelToTableDirective,
    TranslocoPipe,
    MsgPipe,
    AppDatePipe,
    FormsModule,
    TableModule,
    ButtonModule,
    InputTextModule,
    SelectModule,
    ListboxModule,
    PopoverModule,
    RouterLink,
  ],
  templateUrl: './youtube-videos.html',
  styleUrl: './youtube-videos.css',
})
export class YoutubeVideosComponent implements OnInit {
  readonly rowHeight = YT_ROW_HEIGHT;
  private readonly i18n = inject(I18nService);
  readonly linkTitle = (video: YtVideoRow) =>
    linkTitle(video, (key) => this.i18n.t(key));
  readonly duplicateTitle = duplicateTitle;
  /** The list of thumbnails, one for all the rows. */
  private readonly picker = viewChild.required<Popover>('picker');
  /** The video the open list links. */
  readonly pickerVideo = signal<YtVideoRow | null>(null);
  readonly linkFilters = computed(() =>
    LINK_FILTERS.map((f) => ({ ...f, label: this.i18n.t(f.label) })),
  );
  readonly kindFilters = computed(() =>
    KIND_FILTERS.map((f) => ({ ...f, label: this.i18n.t(f.label) })),
  );
  /** By default, the shorts and the missing ones are ignored. */
  readonly kindFilter = signal<KindFilter>('videos');
  readonly videos = signal<YtVideoRow[]>([]);
  readonly choices = signal<LinkChoice[]>([]);
  readonly loading = signal(true);
  readonly refreshing = signal(false);
  readonly message = signal<string | null>(null);
  readonly filterText = signal('');
  readonly linkFilter = signal<LinkFilter>('all');
  /** pk of the channel shown; null for all. */
  readonly channelFilter = signal<number | null>(null);
  readonly channels = signal<YtChannel[]>([]);
  readonly channelOptions = computed(() =>
    this.channels().map((channel) => ({
      label: `${channel.name} (${channel.videos})`,
      value: channel.pk,
    })),
  );
  /** pk of the videos whose link is going to the server. */
  readonly saving = signal<Set<number>>(new Set());

  readonly groupedChoices = computed(() =>
    groupChoices(this.choices(), this.i18n.t('yt.noTournament')),
  );
  private readonly choiceByPk = computed(
    () => new Map(this.choices().map((choice) => [choice.pk, choice])),
  );

  readonly rows = computed(() => {
    const text = this.filterText().trim().toLowerCase();
    const choices = this.choiceByPk();
    const channel = this.channelFilter();
    return this.videos()
      .filter((video) => channel === null || video.channel === channel)
      .filter((video) => keepByKind(video, this.kindFilter()))
      .filter((video) => keepByLink(video, this.linkFilter()))
      .filter((video) => !text || video.title.toLowerCase().includes(text))
      .map((video) => {
        const status = ytStatus(video);
        return {
          ...video,
          status,
          statusKey: status.label,
          dateTime: Date.parse(video.publication_date) || 0,
          durationLabel: formatDuration(video.duration),
          suggested:
            video.suggestion !== null
              ? (choices.get(video.suggestion) ?? null)
              : null,
          thumbnail: `https://i.ytimg.com/vi/${video.video_id}/mqdefault.jpg`,
          youtubeUrl: `https://www.youtube.com/watch?v=${video.video_id}`,
        };
      });
  });

  readonly missingCount = computed(
    () => this.videos().filter((video) => video.missing).length,
  );

  readonly unlinkedCount = computed(
    () => this.videos().filter((video) => video.linked_video === null).length,
  );

  private readonly service = inject(YoutubeVideosService);
  private readonly route = inject(ActivatedRoute);
  protected readonly quota = inject(YoutubeQuotaService);

  ngOnInit(): void {
    // Back from Google: say how the sign in went.
    const outcome = this.route.snapshot.queryParamMap.get('youtube');
    if (outcome === 'connected' || outcome === 'failed') {
      this.message.set(
        this.i18n.t(
          outcome === 'connected' ? 'yt.reconnected' : 'yt.reconnectFailed',
        ),
      );
    }
    this.load();
    this.quota.load();
    this.service.channels().subscribe({
      next: (channels) => this.channels.set(channels),
      error: (e) => console.error('Loading the channels failed', e),
    });
  }

  /** Links the video, or detaches it with null. */
  onLink(video: YtVideoRow, metadataPk: number | null): void {
    this.setSaving(video.pk, true);
    this.service.link(video, metadataPk).subscribe({
      next: () => {
        this.setSaving(video.pk, false);
        // The duplicates and the VideoMetadata's target change: read again.
        this.loadVideos();
      },
      error: (e) => {
        this.setSaving(video.pk, false);
        this.message.set(this.i18n.t('yt.linkFailed'));
        console.error('link failed', e);
      },
    });
  }

  /** The button under which to open the list again, once closed. */
  private reopenUnder: HTMLElement | null = null;

  /**
   * Opens the list of thumbnails under this video's button. Open under
   * another row, it closes there then opens under this one; under the same
   * one, it closes.
   */
  openPicker(event: MouseEvent, video: YtVideoRow): void {
    const target = event.currentTarget as HTMLElement;
    const picker = this.picker();
    if (picker.overlayVisible) {
      const same = this.pickerVideo()?.pk === video.pk;
      this.reopenUnder = same ? null : target;
      if (!same) this.pickerVideo.set(video);
      picker.hide();
      return;
    }
    this.pickerVideo.set(video);
    picker.show(event, target);
  }

  /** The list closed: opened again under another row, if asked there. */
  onPickerHide(): void {
    const target = this.reopenUnder;
    this.reopenUnder = null;
    // Opened again on the next turn: the list fires onHide before it has
    // finished closing, and ignores an opening until then.
    if (target)
      setTimeout(() => target.isConnected && this.picker().show(null, target));
  }

  /** The choice made in the list: links the video, closes the list. */
  onPick(metadataPk: number | null): void {
    const video = this.pickerVideo();
    this.picker().hide();
    if (video && metadataPk !== video.linked_video) {
      this.onLink(video, metadataPk ?? null);
    }
  }

  /** The list's search takes the keyboard as soon as it opens. */
  focusPickerFilter(): void {
    setTimeout(() =>
      document.querySelector<HTMLInputElement>('.link-listbox input')?.focus(),
    );
  }

  /** pk of the video whose deletion waits for a second click. */
  readonly confirmingDelete = signal<number | null>(null);

  /**
   * Deletes the video from the database, not from YouTube: at the first
   * click the button asks for confirmation, at the second it deletes. A
   * missing video whose removal loses no link goes at the first click.
   */
  onDelete(video: YtVideoRow): void {
    if (deleteNeedsConfirm(video) && this.confirmingDelete() !== video.pk) {
      this.confirmingDelete.set(video.pk);
      return;
    }
    this.confirmingDelete.set(null);
    this.setSaving(video.pk, true);
    this.service.remove(video.pk).subscribe({
      next: () => {
        this.setSaving(video.pk, false);
        this.message.set(this.i18n.t('yt.deleted', { title: video.title }));
        this.loadVideos();
      },
      error: (e) => {
        this.setSaving(video.pk, false);
        this.message.set(this.i18n.t('yt.deleteFailed'));
        console.error('delete failed', e);
      },
    });
  }

  /** L'adresse de la page miniature d'une VideoMetadata. */
  metadataQuery(pk: number): { url: string } {
    return { url: this.service.metadataUrl(pk) };
  }

  isSaving(video: YtVideoRow): boolean {
    return this.saving().has(video.pk);
  }

  /** The channel to sign in again: the one shown, or the only one. */
  readonly reconnectTarget = computed(
    () =>
      this.channelFilter() ??
      (this.channels().length === 1 ? this.channels()[0].pk : null),
  );

  /** Sends the browser to Google to sign the channel in; it comes back here. */
  onReconnect(): void {
    const channel = this.reconnectTarget();
    if (channel === null) return;
    this.service.authorize(channel, '/youtube').subscribe({
      next: ({ url }) => window.location.assign(url),
      error: (e) => {
        this.message.set(this.i18n.t('yt.reconnectFailed'));
        console.error('youtube sign in failed', e);
      },
    });
  }

  /** Reads the whole channel on YouTube again, then the list. */
  onRefresh(): void {
    this.refreshing.set(true);
    this.message.set(null);
    this.service.refresh().subscribe({
      next: (result) => {
        this.refreshing.set(false);
        this.message.set(this.i18n.t('yt.refreshed', { count: result.count }));
        this.loadVideos();
        this.quota.load();
      },
      error: (e) => {
        this.refreshing.set(false);
        this.quota.load();
        // The channel's token ended: the user signs it in again from here.
        const ended = e?.error?.code === 'youtube_sign_in';
        this.message.set(
          this.i18n.t(ended ? 'yt.signInEnded' : 'yt.refreshFailed'),
        );
        console.error('youtube refresh failed', e);
      },
    });
  }

  private load(): void {
    forkJoin({
      videos: this.service.overview(),
      choices: this.service.linkChoices(),
    }).subscribe({
      next: ({ videos, choices }) => {
        this.videos.set(videos);
        this.choices.set(choices);
        this.loading.set(false);
      },
      error: (e) => {
        this.loading.set(false);
        console.error('Loading the YouTube videos failed', e);
      },
    });
  }

  private loadVideos(): void {
    this.service.overview().subscribe({
      next: (videos) => this.videos.set(videos),
      error: (e) => console.error('Loading the videos failed', e),
    });
  }

  private setSaving(pk: number, on: boolean): void {
    const next = new Set(this.saving());
    if (on) next.add(pk);
    else next.delete(pk);
    this.saving.set(next);
  }
}

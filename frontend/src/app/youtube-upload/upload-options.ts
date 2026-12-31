import {
  Component,
  computed,
  inject,
  input,
  model,
  OnInit,
  signal,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { TranslocoPipe } from '@jsverse/transloco';
import { SelectModule } from 'primeng/select';
import { SelectButtonModule } from 'primeng/selectbutton';
import { I18nService } from '../core/i18n/i18n.service';
import {
  YoutubeVideosService,
  YtChannel,
} from '../core/services/youtube-videos.service';

/** The value of « do not upload » in the list: a channel is never 0. */
const NO_UPLOAD = 0;

export type UploadPrivacy = 'private' | 'unlisted';

/**
 * Where an upload goes and who sees it: one of the user's channels (the
 * default one first), private or unlisted. Never public: publishing is done
 * on YouTube.
 */
@Component({
  selector: 'app-upload-options',
  imports: [FormsModule, SelectModule, SelectButtonModule, TranslocoPipe],
  template: `
    <label class="upload-field">
      <span>{{ 'ytUpload.channel' | transloco }}</span>
      <p-select
        size="small"
        appendTo="body"
        [options]="channelOptions()"
        optionLabel="name"
        optionValue="pk"
        [ngModel]="channel() ?? NO_UPLOAD"
        (ngModelChange)="channel.set($event === NO_UPLOAD ? null : $event)"
        [placeholder]="'ytUpload.noChannel' | transloco"
      />
    </label>
    @if (channel() !== null) {
      <label class="upload-field">
        <span>{{ 'ytUpload.privacy' | transloco }}</span>
        <p-selectbutton
          size="small"
          [options]="privacies()"
          optionLabel="label"
          optionValue="value"
          [allowEmpty]="false"
          [ngModel]="privacy()"
          (ngModelChange)="privacy.set($event)"
        />
      </label>
    }
  `,
  styles: `
    :host {
      display: inline-flex;
      gap: 0.75rem;
      align-items: end;
    }
    .upload-field {
      display: flex;
      flex-direction: column;
      gap: 0.25rem;
      font-size: 0.85rem;
    }
  `,
})
export class UploadOptionsComponent implements OnInit {
  readonly channel = model<number | null>(null);
  readonly privacy = model<UploadPrivacy>('private');
  /** Offer « do not upload » next to the channels. */
  readonly allowNone = input(false);
  protected readonly NO_UPLOAD = NO_UPLOAD;
  protected readonly channels = signal<YtChannel[]>([]);
  private readonly i18n = inject(I18nService);
  protected readonly privacies = computed(() =>
    (['private', 'unlisted'] as const).map((value) => ({
      value,
      label: this.i18n.t(`ytUpload.${value}`),
    })),
  );
  protected readonly channelOptions = computed(() => {
    const channels = this.channels();
    return this.allowNone()
      ? [{ pk: NO_UPLOAD, name: this.i18n.t('ytUpload.none') }, ...channels]
      : channels;
  });
  private readonly service = inject(YoutubeVideosService);

  ngOnInit(): void {
    this.service.channels().subscribe({
      next: (channels) => {
        this.channels.set(channels);
        if (this.channel() === null) {
          const first = channels.find((c) => c.is_default) ?? channels[0];
          this.channel.set(first?.pk ?? null);
        }
      },
      error: (e) => console.error('Loading the channels failed', e),
    });
  }
}

/** The reason the server gave for refusing an upload, with its code. */
export function uploadRefusal(error: unknown): {
  code: string;
  detail: string;
} {
  const body = (error as { error?: { code?: string; detail?: string } })?.error;
  return { code: body?.code ?? '', detail: body?.detail ?? '' };
}

/** The translation key of what the server said about a refused upload. */
export function uploadRefusalKey(code: string): string {
  const keys: Record<string, string> = {
    no_render: 'ytUpload.noRender',
    no_metadata: 'ytUpload.noMetadata',
    already_queued: 'ytUpload.alreadyQueued',
    already_uploaded: 'ytUpload.alreadyUploaded',
    title: 'ytUpload.title',
  };
  return keys[code] ?? 'ytUpload.failed';
}

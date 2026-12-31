import { inject, Injectable, signal } from '@angular/core';
import { YoutubeVideosService, YtQuota } from './youtube-videos.service';
import { I18nService } from '../i18n/i18n.service';

/** Translates a key with its values. */
type Translate = (key: string, params?: Record<string, unknown>) => string;

/** What an action costs in YouTube quota, for the hover of its button. */
export type QuotaCost = 'refresh' | 'publish' | 'upload_description';

/**
 * The day's YouTube quota, counted by the server: shared by all channels and
 * all users. The buttons that call YouTube show it on hover.
 */
@Injectable({ providedIn: 'root' })
export class YoutubeQuotaService {
  readonly quota = signal<YtQuota | null>(null);
  private readonly service = inject(YoutubeVideosService);
  private readonly i18n = inject(I18nService);

  /** Reads the count again: when a page opens, and after each call. */
  load(): void {
    this.service.quota().subscribe({
      next: (quota) => this.quota.set(quota),
      error: (e) => console.error('Reading the quota failed', e),
    });
  }

  /** The hover text: the estimated cost of the action, and the day's use. */
  hint(cost: QuotaCost): string {
    return quotaHint(
      this.quota(),
      cost,
      (key, params) => this.i18n.t(key, params),
      this.i18n.lang(),
    );
  }
}

export function quotaHint(
  quota: YtQuota | null,
  cost: QuotaCost,
  t: Translate,
  locale: string,
): string {
  if (!quota) return t('quota.loading');
  const units =
    cost === 'refresh'
      ? quota.costs.refresh
      : cost === 'publish'
        ? quota.costs.upload_description + quota.costs.upload_miniature
        : quota.costs.upload_description;
  const reset = new Date(quota.resets_at).toLocaleTimeString(locale, {
    hour: '2-digit',
    minute: '2-digit',
  });
  const left = Math.max(0, quota.limit - quota.used);
  const number = (value: number) => value.toLocaleString(locale);
  return t('quota.hint', {
    units,
    used: number(quota.used),
    limit: number(quota.limit),
    left: number(left),
    reset,
  });
}

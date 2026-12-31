import { formatNumber } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
} from '@angular/core';
import { DiskBytes, GameStorage, RenderCounts } from '../core/models/models';
import { I18nService } from '../core/i18n/i18n.service';

/** A badge: a rendition of the game, filled when its file exists. */
type Badge = { letter: string; labelKey: string; present: boolean };

const GIGABYTE = 1e9;

/**
 * Bytes as gigabytes, one decimal; « 0 » for nothing at all. With a
 * `locale`, the decimal separator is that language's.
 */
export function gigabytes(bytes: number, locale?: string): string {
  if (!bytes) return '0';
  if (locale) return formatNumber(bytes / GIGABYTE, locale, '1.1-1');
  return (bytes / GIGABYTE).toFixed(1);
}

/**
 * A game's badges: the proxy qualities (l, m, h) then the archive (a). An
 * AV1 proxy counts for its quality.
 */
export function badges(storage: GameStorage): Badge[] {
  const has = (quality: string) =>
    storage.proxy_qualities.some((name) => name.split('_')[0] === quality);
  return [
    { letter: 'l', labelKey: 'files.proxyLow', present: has('low') },
    { letter: 'm', labelKey: 'files.proxyMedium', present: has('medium') },
    { letter: 'h', labelKey: 'files.proxyHigh', present: has('high') },
    { letter: 'a', labelKey: 'files.archive', present: storage.archive },
  ];
}

/** What the disk space column says, on hover (translation key). */
export const DISK_TITLE = 'files.diskTitle';

/** What a tournament's disk space column says, on hover (key). */
export const TOURNAMENT_DISK_TITLE = 'files.tournamentDiskTitle';

/** What a bar needs: bytes per kind of file. */
export type HasBytes = { bytes: DiskBytes };

/** A piece of the bar: a kind of file and its share of the total. */
export type DiskPart = {
  key: keyof DiskBytes;
  /** Translation key of the kind of file. */
  labelKey: string;
  bytes: number;
  /** In percent of the game's total. */
  share: number;
};

const PART_LABELS: Record<DiskPart['key'], string> = {
  original: 'files.partOriginal',
  archive: 'files.partArchive',
  proxy: 'files.partProxy',
  render: 'files.partRender',
  other: 'files.partOther',
};

/**
 * The pieces of the bar, in order; empty when nothing is on disk. « Other »
 * only when it is given: for a tournament.
 */
export function diskParts(storage: HasBytes): DiskPart[] {
  const total = totalBytes(storage);
  if (total <= 0) return [];
  return (Object.keys(PART_LABELS) as DiskPart['key'][])
    .filter((key) => storage.bytes[key] !== undefined)
    .map((key) => ({
      key,
      labelKey: PART_LABELS[key],
      bytes: storage.bytes[key] ?? 0,
      share: (100 * (storage.bytes[key] ?? 0)) / total,
    }));
}

/** The space a game or a tournament takes on disk, everything included. */
export function totalBytes(storage: HasBytes | undefined): number {
  if (!storage) return -1;
  const { original, archive, proxy, render, other } = storage.bytes;
  return original + archive + proxy + render + (other ?? 0);
}

/** A game's renditions present on disk, as badges. */
@Component({
  selector: 'app-game-files',
  template: `
    @if (storage(); as storage) {
      <span class="badges">
        @for (badge of badges(); track badge.letter) {
          <span
            class="badge"
            [class.present]="badge.present"
            [class.archive]="badge.letter === 'a'"
            [title]="badge.title"
            >{{ badge.letter }}</span
          >
        }
      </span>
    } @else {
      …
    }
  `,
  styles: `
    .badges {
      display: inline-flex;
      gap: 2px;
    }
    .badge {
      display: inline-grid;
      place-items: center;
      width: 1.3em;
      height: 1.3em;
      border-radius: 4px;
      font-size: 0.8rem;
      font-weight: 600;
      border: 1px solid var(--border);
      color: var(--border-strong);
      opacity: 0.55;
    }
    /* The colours of the disk bar: proxy and archive. */
    .badge.present {
      background: var(--file-proxy);
      border-color: var(--file-proxy);
      color: #fff;
      opacity: 1;
    }
    .badge.present.archive {
      background: var(--file-archive);
      border-color: var(--file-archive);
    }
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class GameFilesComponent {
  /** `undefined` until the sizes have arrived. */
  readonly storage = input<GameStorage | undefined>();

  private readonly i18n = inject(I18nService);

  readonly badges = computed(() => {
    const storage = this.storage();
    return (storage ? badges(storage) : []).map((badge) => ({
      ...badge,
      title: this.i18n.t(
        badge.present ? 'files.badgePresent' : 'files.badgeAbsent',
        { label: this.i18n.t(badge.labelKey) },
      ),
    }));
  });
}

/** The render badges, from the lightest to the heaviest. */
const RENDER_BADGES: {
  key: keyof RenderCounts;
  letter: string;
  label: string;
}[] = [
  { key: 'low', letter: 'l', label: 'low' },
  { key: 'medium', letter: 'm', label: 'medium' },
  { key: 'high', letter: 'h', label: 'high' },
  { key: 'youtube', letter: 'y', label: 'YouTube' },
];

/** A publishable render: high or YouTube. Without it, neither thumbnail nor upload. */
export function publishable(
  renders: Partial<RenderCounts> | null | undefined,
): boolean {
  return Boolean(renders?.high || renders?.youtube);
}

/**
 * A game's rank by its renders, for sorting: YouTube, then high, then
 * medium, then low, then nothing.
 */
export function renderRank(
  renders: Partial<RenderCounts> | null | undefined,
): number {
  return RENDER_BADGES.reduce(
    (rank, badge, index) =>
      rank + ((renders?.[badge.key] ?? 0) > 0 ? 2 ** index : 0),
    0,
  );
}

/**
 * The renders of a game or a thumbnail, as badges like its files: low (l),
 * medium (m), high (h) and YouTube (y). Without high or YouTube, all are red:
 * no thumbnail nor upload possible.
 */
@Component({
  selector: 'app-game-renders',
  template: `
    <span class="badges" [class.missing]="!publishable()">
      @for (badge of badges(); track badge.letter) {
        <span
          class="badge"
          [class.present]="badge.count > 0"
          [title]="badge.title"
          >{{ badge.letter }}</span
        >
      }
    </span>
  `,
  styles: `
    .badges {
      display: inline-flex;
      gap: 2px;
    }
    .badge {
      display: inline-grid;
      place-items: center;
      width: 1.3em;
      height: 1.3em;
      border-radius: 4px;
      font-size: 0.8rem;
      font-weight: 600;
      border: 1px solid var(--border);
      color: var(--border-strong);
      opacity: 0.55;
    }
    /* The colour of the renders in the disk bar. */
    .badge.present {
      background: var(--file-render);
      border-color: var(--file-render);
      color: #fff;
      opacity: 1;
    }
    .missing .badge:not(.present) {
      border-color: var(--error);
      color: var(--error);
      opacity: 1;
    }
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class GameRendersComponent {
  /** The renders on disk, by quality. */
  readonly renders = input<Partial<RenderCounts> | null | undefined>(null);
  private readonly i18n = inject(I18nService);
  protected readonly publishable = computed(() => publishable(this.renders()));
  protected readonly badges = computed(() =>
    RENDER_BADGES.map((badge) => {
      const count = this.renders()?.[badge.key] ?? 0;
      return {
        letter: badge.letter,
        count,
        title: this.i18n.t(count ? 'files.renderCount' : 'files.noRender', {
          count,
          label: badge.label,
        }),
      };
    }),
  );
}

/**
 * The space a game takes on disk, in a cell: a bar shared between the kinds
 * of files, then the sum in GB.
 */
@Component({
  selector: 'app-game-disk',
  template: `
    @if (storage(); as storage) {
      <span class="bar" [title]="detail()">
        @for (part of parts(); track part.key) {
          <span
            class="part"
            [class]="'part ' + part.key"
            [style.width.%]="part.share"
          ></span>
        }
      </span>
      <span class="total" [title]="detail()">{{ total() }}</span>
    } @else {
      …
    }
  `,
  styles: `
    :host {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      white-space: nowrap;
    }
    .bar {
      display: inline-flex;
      width: 80px;
      height: 10px;
      border-radius: 3px;
      overflow: hidden;
      background: var(--surface-3);
    }
    .part {
      height: 100%;
    }
    .original {
      background: var(--file-original);
    }
    .archive {
      background: var(--file-archive);
    }
    .proxy {
      background: var(--file-proxy);
    }
    .render {
      background: var(--file-render);
    }
    .other {
      background: var(--file-other);
    }
    .total {
      font-variant-numeric: tabular-nums;
      min-width: 4.5em;
      text-align: right;
    }
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class GameDiskComponent {
  /** `undefined` until the sizes have arrived. */
  readonly storage = input<HasBytes | undefined>();
  private readonly i18n = inject(I18nService);

  readonly parts = computed(() => {
    const storage = this.storage();
    return storage ? diskParts(storage) : [];
  });

  readonly total = computed(() =>
    this.i18n.t('files.gigabytes', {
      value: gigabytes(
        Math.max(totalBytes(this.storage()), 0),
        this.i18n.lang(),
      ),
    }),
  );

  /** The detail on hover: each piece in GB. */
  readonly detail = computed(() => {
    const storage = this.storage();
    if (!storage) return '';
    return diskParts(storage)
      .map((part) =>
        this.i18n.t('files.partDetail', {
          label: this.i18n.t(part.labelKey),
          value: gigabytes(part.bytes, this.i18n.lang()),
        }),
      )
      .join('\n');
  });
}

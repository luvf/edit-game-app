import {
  badges,
  diskParts,
  gigabytes,
  publishable,
  renderRank,
  totalBytes,
} from './game-files';
import { GameStorage, RenderCounts } from '../core/models/models';

function storage(overrides: Partial<GameStorage> = {}): GameStorage {
  return {
    proxy_qualities: [],
    archive: false,
    bytes: { original: 0, archive: 0, proxy: 0, render: 0 },
    ...overrides,
  };
}

describe('game-files', () => {
  it('fills the badges of the renditions present', () => {
    const found = badges(
      storage({ proxy_qualities: ['low', 'high_av1'], archive: true }),
    );
    expect(found.map((b) => `${b.letter}${b.present ? '+' : '-'}`)).toEqual([
      'l+',
      'm-',
      'h+',
      'a+',
    ]);
  });

  it('writes gigabytes with one decimal', () => {
    expect(gigabytes(25_530_791_393)).toBe('25.5');
    expect(gigabytes(0)).toBe('0');
  });

  it('shares the bar between the kinds of files', () => {
    const parts = diskParts(
      storage({ bytes: { original: 0, archive: 3, proxy: 1, render: 0 } }),
    );
    expect(parts.map((part) => part.share)).toEqual([0, 75, 25, 0]);
    expect(diskParts(storage())).toEqual([]);
  });

  it('sorts the sizes not arrived yet last', () => {
    expect(totalBytes(undefined)).toBe(-1);
    expect(
      totalBytes(
        storage({ bytes: { original: 1, archive: 4, proxy: 2, render: 3 } }),
      ),
    ).toBe(10);
  });
});

describe('game-files : tournois', () => {
  it('adds the other files of the folder when they are given', () => {
    const tournament = {
      bytes: { original: 2, archive: 1, proxy: 0, render: 0, other: 1 },
    };

    expect(diskParts(tournament).map((part) => part.key)).toEqual([
      'original',
      'archive',
      'proxy',
      'render',
      'other',
    ]);
    expect(diskParts(tournament)[4].share).toBe(25);
    expect(totalBytes(tournament)).toBe(4);
  });

  it('shows none for a game', () => {
    expect(
      diskParts(
        storage({ bytes: { original: 1, archive: 0, proxy: 0, render: 0 } }),
      ).length,
    ).toBe(4);
  });
});

describe('renderRank', () => {
  const renders = (counts: Partial<RenderCounts>): RenderCounts => ({
    low: 0,
    medium: 0,
    high: 0,
    youtube: 0,
    ...counts,
  });

  it('puts YouTube first, then high, medium, low, then nothing', () => {
    expect(renderRank(renders({ youtube: 1 }))).toBeGreaterThan(
      renderRank(renders({ high: 3, medium: 1, low: 1 })),
    );
    expect(renderRank(renders({ high: 1 }))).toBeGreaterThan(
      renderRank(renders({ medium: 2, low: 1 })),
    );
    expect(renderRank(renders({ medium: 1 }))).toBeGreaterThan(
      renderRank(renders({ low: 1 })),
    );
    expect(renderRank(renders({ low: 1 }))).toBeGreaterThan(renderRank(null));
  });

  it('calls publishable only a high or YouTube render', () => {
    expect(publishable(renders({ low: 1, medium: 1 }))).toBe(false);
    expect(publishable(renders({ high: 1 }))).toBe(true);
    expect(publishable(renders({ youtube: 1 }))).toBe(true);
    expect(publishable(undefined)).toBe(false);
  });
});

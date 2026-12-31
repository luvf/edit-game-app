import { translateIn } from '../core/i18n/i18n.testing';

const t = translateIn('fr');
import { quotaHint } from '../core/services/youtube-quota.service';
import { youtubeColumn } from '../tournament-games-view/tournament-games-view';

describe('quotaHint', () => {
  const quota = {
    used: 2_340,
    limit: 10_000,
    resets_at: '2026-11-17T08:00:00Z',
    costs: { refresh: 41, upload_description: 50, upload_miniature: 50 },
  };

  it('tells what the action costs and what the day has used', () => {
    const hint = quotaHint(quota, 'publish', t, 'fr');
    expect(hint).toContain('≈ 100 unités');
    expect(hint).toContain('reste');
    expect(quotaHint(quota, 'refresh', t, 'fr')).toContain('≈ 41 unités');
  });

  it('waits for the quota before telling numbers', () => {
    expect(quotaHint(null, 'refresh', t, 'fr')).toContain(
      'en cours de lecture',
    );
  });
});

describe('youtubeColumn', () => {
  const yt = (pk: number, privacy_status: string) => ({
    pk,
    title: `T${pk}`,
    video_id: `v${pk}`,
    channel: 'JuggerParis',
    privacy_status,
    scheduled: false,
    publication_date: '2026-10-01T10:00:00Z',
  });

  it('shows the target status, and offers the others when there are several', () => {
    const column = youtubeColumn({
      yt_videos: [yt(2, 'public'), yt(1, 'unlisted')],
      yt_target: 1,
    });
    expect(t(column.ytStatus?.label ?? '')).toBe('Non répertoriée');
    expect(column.ytCount).toBe(2);
    expect(column.ytOptions.map((o) => o.value)).toEqual([2, 1]);
  });

  it('is empty without a linked video', () => {
    const column = youtubeColumn({ yt_videos: [], yt_target: null });
    expect([column.ytStatus, column.ytCount]).toEqual([null, 0]);
  });
});

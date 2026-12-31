import { translateIn } from './i18n/i18n.testing';

const t = translateIn('fr');
import { ytStatus } from './yt-status';

describe('ytStatus', () => {
  const now = Date.parse('2026-11-16T12:00:00Z');
  const video = (
    privacy_status: string,
    publication_date: string,
    scheduled = false,
  ) => ({
    privacy_status,
    publication_date,
    scheduled,
  });

  it('names each privacy in French', () => {
    expect(
      t(ytStatus(video('public', '2026-10-01T10:00:00Z'), now).label),
    ).toBe('Publique');
    expect(
      t(ytStatus(video('unlisted', '2026-10-01T10:00:00Z'), now).label),
    ).toBe('Non répertoriée');
    expect(ytStatus(video('private', '2026-10-01T10:00:00Z'), now)).toEqual({
      label: 'yt.status.private',
      date: null,
      overdue: false,
    });
  });

  it('dates a scheduled video, overdue once the date has passed', () => {
    const coming = ytStatus(
      video('private', '2026-12-01T18:00:00Z', true),
      now,
    );
    expect(t(coming.label)).toBe('Programmée');
    expect(coming.date?.toISOString()).toBe('2026-12-01T18:00:00.000Z');
    expect(coming.overdue).toBeFalse();
    expect(
      ytStatus(video('private', '2026-11-01T18:00:00Z', true), now).overdue,
    ).toBeTrue();
  });

  it('calls missing a video YouTube no longer has', () => {
    const status = ytStatus({
      privacy_status: 'public',
      publication_date: '2026-01-01T00:00:00Z',
      scheduled: false,
      missing: true,
    });
    expect(t(status.label)).toBe('Introuvable');
    expect(status.missing).toBeTrue();
  });
});

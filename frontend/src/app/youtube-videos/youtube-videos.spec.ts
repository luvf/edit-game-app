import { msgIn, translateIn } from '../core/i18n/i18n.testing';

const fr = msgIn('fr');
const t = translateIn('fr');
import {
  LinkFilter,
  deleteNeedsConfirm,
  duplicateTitle,
  formatDuration,
  groupChoices,
  keepByKind,
  keepByLink,
  linkTitle,
} from './youtube-videos';

describe('keepByLink', () => {
  const free = { linked_video: null, suggestion: null, shared: 0 };
  const suggested = { linked_video: null, suggestion: 4, shared: 0 };
  const linked = { linked_video: 7, suggestion: null, shared: 1 };
  const twice = { linked_video: 8, suggestion: null, shared: 2 };
  const kept = (filter: LinkFilter) =>
    [free, suggested, linked, twice].filter((v) => keepByLink(v, filter));

  it('keeps the unlinked videos, those with a suggestion, or the linked ones', () => {
    expect(kept('unlinked')).toEqual([free, suggested]);
    expect(kept('suggested')).toEqual([suggested]);
    expect(kept('linked')).toEqual([linked, twice]);
    expect(kept('duplicates')).toEqual([twice]);
    expect(kept('all').length).toBe(4);
  });
});

describe('groupChoices', () => {
  it('groups the metadata by tournament, in the order received', () => {
    const groups = groupChoices([
      {
        pk: 1,
        name: '04110 mh vs lp',
        video_name: 'MH vs LP',
        tournament: 'DM27',
      },
      { pk: 2, name: '04111 pp vs zk', video_name: '', tournament: 'DM27' },
      { pk: 3, name: 'x', video_name: '', tournament: '' },
    ]);
    expect(groups.map((g) => g.label)).toEqual(['DM27', 'Sans tournoi']);
    expect(groups[0].items).toEqual([
      { label: '04110 mh vs lp — MH vs LP', value: 1 },
      { label: '04111 pp vs zk', value: 2 },
    ]);
  });
});

describe('keepByKind', () => {
  const video = { is_short: false, missing: false };
  const short = { is_short: true, missing: false };
  const gone = { is_short: false, missing: true };

  it('ignores the shorts and the missing ones by default', () => {
    expect(keepByKind(video, 'videos')).toBeTrue();
    expect(keepByKind(short, 'videos')).toBeFalse();
    expect(keepByKind(gone, 'videos')).toBeFalse();
  });

  it('only shows the shorts still on YouTube', () => {
    expect(keepByKind(short, 'shorts')).toBeTrue();
    expect(keepByKind(video, 'shorts')).toBeFalse();
    expect(keepByKind({ is_short: true, missing: true }, 'shorts')).toBeFalse();
  });

  it('only shows the missing ones', () => {
    expect(keepByKind(gone, 'missing')).toBeTrue();
    expect(keepByKind(video, 'missing')).toBeFalse();
  });

  it('shows everything', () => {
    expect(keepByKind(short, 'all')).toBeTrue();
    expect(keepByKind(gone, 'all')).toBeTrue();
  });
});

describe('formatDuration', () => {
  it('writes minutes and seconds', () => {
    expect(formatDuration(125)).toBe('2:05');
  });

  it('writes the hours', () => {
    expect(formatDuration(3723)).toBe('1:02:03');
  });

  it('says nothing without a duration', () => {
    expect(formatDuration(null)).toBe('');
  });
});

describe('deleteNeedsConfirm', () => {
  it('asks for confirmation for a video still on YouTube', () => {
    expect(
      deleteNeedsConfirm({ missing: false, linked_video: null, shared: 0 }),
    ).toBeTrue();
  });

  it('deletes a free missing one without confirming', () => {
    expect(
      deleteNeedsConfirm({ missing: true, linked_video: null, shared: 0 }),
    ).toBeFalse();
  });

  it('deletes a duplicate missing one without confirming', () => {
    expect(
      deleteNeedsConfirm({ missing: true, linked_video: 3, shared: 2 }),
    ).toBeFalse();
  });

  it('asks for confirmation for the only link of a thumbnail', () => {
    expect(
      deleteNeedsConfirm({ missing: true, linked_video: 3, shared: 1 }),
    ).toBeTrue();
  });
});

describe('linkTitle', () => {
  it('names the linked miniature and its tournament', () => {
    expect(
      linkTitle(
        {
          linked_video: 3,
          linked_name: 'pawns vs zonis',
          linked_tournament: 'DM26',
        },
        t,
      ),
    ).toBe('pawns vs zonis — DM26');
  });

  it('invites to link an unlinked video', () => {
    expect(
      linkTitle(
        {
          linked_video: null,
          linked_name: null,
          linked_tournament: null,
        },
        t,
      ),
    ).toBe('Raccorder à une miniature');
  });
});

describe('duplicateTitle', () => {
  it('says how many videos share the miniature, and which one it updates', () => {
    expect(fr(duplicateTitle({ shared: 2, is_target: true }))).toBe(
      '2 vidéos sur cette miniature. La publication de cette miniature met à jour cette vidéo.',
    );
    expect(fr(duplicateTitle({ shared: 3, is_target: false }))).toContain(
      'une autre vidéo',
    );
  });
});

import { msgIn, translateIn } from '../core/i18n/i18n.testing';

const t = translateIn('fr');
const fr = msgIn('fr');

import {
  Draft,
  gameNumbers,
  locate,
  offsets,
  parseClock,
  parseTimecode,
  problems,
  timecode,
} from './validation';

describe('validation helpers', () => {
  it('places an instant of the take in its chapter', () => {
    expect(offsets([534.5, 534.5, 100])).toEqual([0, 534.5, 1069]);
    expect(locate([534.5, 534.5], 600)).toEqual({ file: 1, time: 65.5 });
    expect(locate([534.5, 534.5], 10)).toEqual({ file: 0, time: 10 });
  });

  it('reads a clock', () => {
    expect(parseClock('1:02:05')).toBe(3725);
    expect(parseClock('8:50')).toBe(530);
    expect(parseClock('abc')).toBeNull();
  });

  it('numbers the games after those already in the tournament', () => {
    const draft = (
      key: string,
      start: number,
      takeOrder: number,
      gameNumber: number | null = null,
    ) => ({
      key,
      take: takeOrder,
      takeOrder,
      proposal: null,
      start,
      end: start + 600,
      endTake: 0,
      proposed: null,
      field: 3,
      day: 1,
      gameNumber,
      team1: null,
      team2: null,
      winCondition: '',
      game: null,
    });
    const numbers = gameNumbers(
      [draft('b', 2000, 0), draft('a', 100, 0), draft('c', 0, 1)],
      [
        { field: 3, day: 1, game: 4 },
        { field: 7, day: 1, game: 9 },
      ],
    );

    expect([...numbers.entries()]).toEqual([
      ['a', 5],
      ['b', 6],
      ['c', 7],
    ]);
  });

  it('keeps a number typed by hand, and goes on after it', () => {
    const draft = (key: string, start: number, gameNumber: number | null) => ({
      key,
      take: 0,
      takeOrder: 0,
      proposal: null,
      start,
      end: start + 600,
      endTake: 0,
      proposed: null,
      field: 3,
      day: 1,
      gameNumber,
      team1: null,
      team2: null,
      winCondition: '',
      game: null,
    });
    const numbers = gameNumbers(
      [draft('a', 0, null), draft('b', 1000, 10), draft('c', 2000, null)],
      [],
    );
    expect([...numbers.values()]).toEqual([1, 10, 11]);
  });

  it('writes and reads timecodes like the game page', () => {
    expect(timecode(0)).toBe('00:00:00');
    // The frames counted at 60 per second, like a game's page.
    expect(timecode(3725.5)).toBe('62:01:46');
    expect(parseTimecode(timecode(3725.5))).toBeCloseTo(3725.5, 1);
    expect(parseTimecode('12:61:00')).toBeNull();
  });

  describe('what keeps a game from being made', () => {
    const base: Draft = {
      key: 'a',
      take: 1,
      proposal: null,
      start: 100,
      end: 1500,
      endTake: 1,
      proposed: null,
      field: 3,
      day: 1,
      gameNumber: null,
      team1: '/api/teams/1/',
      team2: '/api/teams/2/',
      winCondition: '',
      game: null,
    };
    // Take 1 of 3000 s then take 2 of 1000 s, the same day; take 3 the next day.
    const starts: Record<number, number> = { 1: 0, 2: 3000, 3: 4000 };
    const context = (others = [base]) => ({
      length: (take: number) => (take === 1 ? 3000 : 1000),
      at: (take: number, seconds: number) => starts[take] + seconds,
      day: (take: number) => (take === 3 ? 2 : 1),
      others,
      taken: new Set(['03104']),
      number: (d: { key: string }) => (d.key === 'a' ? '03101' : '03102'),
      game: () => 1,
    });

    it('lets a complete game through', () => {
      expect(problems(base, context())).toEqual([]);
    });

    it('says what is wrong, part by part', () => {
      const parts = (draft: Draft) =>
        problems(draft, context()).map((p) => p.part);
      expect(parts({ ...base, end: 50 })).toEqual(['bounds']);
      expect(parts({ ...base, end: 4000 })).toEqual(['bounds']);
      expect(parts({ ...base, team2: null })).toEqual([]);
      expect(parts({ ...base, team2: base.team1 })).toEqual(['teams']);
      expect(parts({ ...base, field: 0 })).toEqual(['number']);
    });

    it('lets a game run on in the next take of its day', () => {
      const texts = (draft: Draft) =>
        problems(draft, context()).map((p) => fr(p));
      expect(texts({ ...base, start: 2800, endTake: 2, end: 600 })).toEqual([]);
      expect(texts({ ...base, start: 2800, endTake: 3, end: 600 })).toContain(
        "Une game ne passe pas d'un jour à l'autre.",
      );
      expect(texts({ ...base, take: 2, start: 500, end: 100 })).toContain(
        'La fin est avant le début.',
      );
    });

    it('refuses a game overlapping another of its take, or a number taken', () => {
      const other = { ...base, key: 'b', start: 1000, end: 2000 };
      expect(fr(problems(base, context([base, other]))[0])).toContain('03102');
      expect(
        fr(problems(base, { ...context(), taken: new Set(['03101']) })[0]),
      ).toContain('déjà');
    });
  });
});

import { msgIn } from '../core/i18n/i18n.testing';

const fr = msgIn('fr');
import {
  defaultTimeLimit,
  NO_TIME_LIMIT,
  sortedWinConditions,
  timeLimitFromServer,
  timeLimitLabel,
  timeLimitToServer,
  winConditionText,
} from './match-conditions';

describe('defaultTimeLimit', () => {
  it('plays a one-set match against the clock', () => {
    expect(defaultTimeLimit('1a8')).toBe(25);
    expect(defaultTimeLimit('1a10')).toBe(35);
  });

  it('plays a match in sets without one', () => {
    for (const condition of ['2a5', '3a5', '3a7', '5a5']) {
      expect(defaultTimeLimit(condition)).toBe(NO_TIME_LIMIT);
    }
  });

  it('ignores case and spaces', () => {
    expect(defaultTimeLimit(' 1A8 ')).toBe(25);
  });

  it('leaves an unknown condition alone', () => {
    expect(defaultTimeLimit('1a10+2v')).toBeUndefined();
  });
});

describe('timeLimitLabel', () => {
  it('reads minutes, or no limit', () => {
    expect(fr(timeLimitLabel(30))).toBe('30 min');
    expect(fr(timeLimitLabel(NO_TIME_LIMIT))).toBe('Pas de limite');
  });
});

describe('the server value', () => {
  it('keeps no limit as null', () => {
    expect(timeLimitToServer(NO_TIME_LIMIT)).toBeNull();
    expect(timeLimitFromServer(null)).toBe(NO_TIME_LIMIT);
  });

  it('keeps minutes as they are', () => {
    expect(timeLimitToServer(35)).toBe(35);
    expect(timeLimitFromServer(35)).toBe(35);
  });
});

describe('sortedWinConditions', () => {
  it('puts the conditions starting with the typed text first', () => {
    expect(sortedWinConditions('3')).toEqual([
      '3a5',
      '3a7',
      '1a8',
      '1a10',
      '2a5',
      '5a5',
    ]);
  });

  it('brings up the whole family of a chosen condition', () => {
    expect(sortedWinConditions('3a5').slice(0, 2)).toEqual(['3a5', '3a7']);
    expect(sortedWinConditions('1a10').slice(0, 2)).toEqual(['1a8', '1a10']);
  });

  it('keeps every condition, even for a free one', () => {
    expect(sortedWinConditions('2a5+1v')).toEqual([
      '2a5',
      '1a8',
      '1a10',
      '3a5',
      '3a7',
      '5a5',
    ]);
  });

  it('keeps the usual order when nothing is typed', () => {
    expect(sortedWinConditions(' ')[0]).toBe('1a8');
  });
});

describe('winConditionText', () => {
  it('says first to y points for a single set', () => {
    expect(winConditionText('1a10', NO_TIME_LIMIT)).toBe('First to 10 points.');
  });

  it('says how many sets of how many points otherwise', () => {
    expect(winConditionText('3a5', NO_TIME_LIMIT)).toBe('3 sets of 5 points.');
  });

  it('ends on the time limit when there is one', () => {
    expect(winConditionText('1a8', 25)).toBe(
      'First to 8 points, or 25 minutes real time.',
    );
  });

  it('reads the start of a longer code', () => {
    expect(winConditionText('1a10+2v', 35)).toBe(
      'First to 10 points, or 35 minutes real time.',
    );
  });

  it('has nothing to say about a code it cannot read', () => {
    expect(winConditionText('finale', NO_TIME_LIMIT)).toBeNull();
    expect(winConditionText('', 25)).toBeNull();
  });
});

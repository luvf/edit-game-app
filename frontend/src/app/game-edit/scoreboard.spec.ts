import {
  buildStates,
  closingState,
  pairStartScore,
  parseSetScores,
  readSetScores,
  scorers,
  scoringEvents,
  stateAt,
  stateAtFrame,
} from './scoreboard';

/**
 * These cases are those of `scratchpad`/`test_scoreboard.py` on the Python
 * side: the rule is kept twice, and only tests on the same cases keep it
 * from diverging on one side unnoticed.
 *
 * One difference of form is on purpose: the Python merges identical
 * consecutive states so as not to draw the same picture twice, here one per
 * row is kept. The content must agree.
 */

const point = (frame: number, scored?: 'left' | 'right' | 'nopoint') => ({
  in: frame,
  point: scored,
});

describe('buildStates', () => {
  it('returns one state per point', () => {
    expect(buildStates([point(0), point(600), point(1200)], []).length).toBe(3);
  });

  it('gives the score at the start of the point, not its end', () => {
    const states = buildStates([point(0, 'left'), point(600)], []);

    expect(states[0].leftScore).toBe(0);
    expect(states[1].leftScore).toBe(1);
  });

  it("l'equipe 1 commence a gauche", () => {
    expect(buildStates([point(0)], [])[0].left).toBe('team1');
  });

  it('without a point, no state', () => {
    expect(buildStates([], []).length).toBe(0);
  });
});

describe('closingState', () => {
  it('counts the last point, which buildStates does not show', () => {
    const points = [point(0, 'left')];

    expect(buildStates(points, [])[0].leftScore).toBe(0);
    expect(closingState(points, []).leftScore).toBe(1);
  });

  it('gives a point to the team on that side', () => {
    expect(closingState([point(0, 'left')], []).left).toBe('team1');
  });

  it('a side switch moves the teams, not the scores', () => {
    const last = closingState(
      [point(0, 'left'), point(600)],
      [{ type: 'SideSwitch', tc: 300 }],
    );

    expect(last.left).toBe('team2');
    // team1 scored, and is now on the right.
    expect(last.leftScore).toBe(0);
    expect(last.rightScore).toBe(1);
  });

  it('two switches bring back the start', () => {
    const last = closingState(
      [point(0), point(600)],
      [
        { type: 'SideSwitch', tc: 100 },
        { type: 'SideSwitch', tc: 200 },
      ],
    );

    expect(last.left).toBe('team1');
  });

  it('a set end archives the score and resets it', () => {
    const last = closingState(
      [point(0, 'left'), point(60, 'left'), point(600)],
      [{ type: 'SetEnd', tc: 300 }],
    );

    expect(last.finishedSets).toEqual([{ team1: 2, team2: 0 }]);
    expect(last.leftScore).toBe(0);
    expect(last.setNumber).toBe(2);
  });

  it('applies the events in timecode order', () => {
    const last = closingState(
      [point(0, 'left'), point(600, 'left')],
      [
        { type: 'SetEnd', tc: 300 },
        { type: 'SideSwitch', tc: 300 },
      ],
    );

    expect(last.finishedSets).toEqual([{ team1: 1, team2: 0 }]);
    // after the switch team2 moved to the left: the second point marked
    // `left` goes to it, not to team1.
    expect(last.left).toBe('team2');
    expect(last.leftScore).toBe(1);
  });

  it('a point without a side changes nothing', () => {
    expect(closingState([point(0, 'nopoint'), point(600)], []).leftScore).toBe(
      0,
    );
  });
});

describe('scorers', () => {
  it('gives the point to the team on that side', () => {
    expect(scorers([point(0, 'left'), point(600, 'right')], [])).toEqual([
      'team1',
      'team2',
    ]);
  });

  it('a side switch changes the team scoring on the left', () => {
    const found = scorers(
      [point(0, 'left'), point(600, 'left')],
      [{ type: 'SideSwitch', tc: 300 }],
    );

    // Both points are marked on the left of the field, by two teams.
    expect(found).toEqual(['team1', 'team2']);
  });

  it('a point without a side belongs to nobody', () => {
    expect(scorers([point(0), point(600, 'nopoint')], [])).toEqual([
      null,
      null,
    ]);
  });

  it('returns one entry per point, in order', () => {
    expect(scorers([point(0), point(60), point(120)], []).length).toBe(3);
  });

  it('without a point, nothing', () => {
    expect(scorers([], [])).toEqual([]);
  });
});

describe('scoringEvents', () => {
  it('drops the warnings, which change neither side nor set', () => {
    const kept = scoringEvents([
      { type: 'Warning', tc: 10 },
      { type: 'SideSwitch', tc: 20 },
      { type: 'SetEnd', tc: 30 },
    ]);

    expect(kept).toEqual([
      { type: 'SideSwitch', tc: 20 },
      { type: 'SetEnd', tc: 30 },
    ]);
  });

  it('drops the false starts, which do not count', () => {
    const kept = scoringEvents([
      { type: 'FalseStart', tc: 10 },
      { type: 'SideSwitch', tc: 20 },
    ]);

    expect(kept).toEqual([{ type: 'SideSwitch', tc: 20 }]);
  });
});

describe('stateAt', () => {
  it('bounds the index at both ends', () => {
    const states = buildStates([point(0, 'left'), point(600)], []);

    expect(stateAt(states, 99).leftScore).toBe(1);
    expect(stateAt(states, -5).leftScore).toBe(0);
  });

  it('without a state, returns the start', () => {
    expect(stateAt([], 0).left).toBe('team1');
    expect(stateAt([], 0).leftScore).toBe(0);
  });
});

describe('score de depart', () => {
  it('the dash separates the sets', () => {
    expect(parseSetScores('10-3')).toEqual([10, 3]);
    expect(parseSetScores('')).toEqual([]);
  });

  it('pads the shorter with zeros on the right', () => {
    expect(pairStartScore([10, 3], [8])).toEqual({
      team1: [10, 3],
      team2: [8, 0],
    });
    expect(pairStartScore([], [])).toBeUndefined();
  });

  it('reads a list like text', () => {
    expect(readSetScores([10, 3])).toEqual([10, 3]);
    expect(readSetScores('4-x')).toEqual([4, 0]);
  });

  it('the scoreboard starts from the given score', () => {
    const start = { team1: [3], team2: [2] };
    const states = buildStates([point(0, 'left'), point(600)], [], start);

    expect(states[0].leftScore).toBe(3);
    expect(states[0].rightScore).toBe(2);
    expect(states[1].leftScore).toBe(4);
  });

  it('the numbers before the last are finished sets', () => {
    const start = { team1: [10, 3], team2: [8, 0] };
    const state = buildStates([point(0)], [], start)[0];

    expect(state.finishedSets).toEqual([{ team1: 10, team2: 8 }]);
    expect(state.setNumber).toBe(2);
    expect(state.leftScore).toBe(3);
  });

  it('without a point, the player already shows the starting score', () => {
    const start = { team1: [3], team2: [2] };

    expect(stateAtFrame([], [], 0, start).leftScore).toBe(3);
  });
});

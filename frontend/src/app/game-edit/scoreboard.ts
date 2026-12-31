/**
 * What the scoreboard says, at a given point of the edit.
 *
 * It is the same rule as `jugger_video_manipulation/scoreboard.py`, kept
 * twice: here to show it while editing, there to draw it in the video. Both
 * test suites cover the same cases, which is the only thing that keeps them
 * from silently diverging.
 *
 * No score is stored. It follows from the points and events, so a cut file
 * cannot hold a score that contradicts its points.
 */

/** A point of the cut, in rush frames. */
export type ScoringPoint = {
  in: number;
  point?: 'left' | 'right' | 'nopoint';
};

/** An event that changes how the score reads, without drawing anything. */
export type ScoringEvent = {
  type: 'SideSwitch' | 'SetEnd';
  tc: number;
};

/** A finished set, seen as the totals of both teams. */
export type SetScore = {
  team1: number;
  team2: number;
};

/**
 * The score when the recording starts, for a game already under way.
 *
 * One number per set for each team, from oldest to newest, both lists of
 * the same length: all but the last are finished sets, the last is the set
 * in progress. It replaces the few-frame points laid to catch up the score.
 */
export type StartScore = {
  team1: number[];
  team2: number[];
};

/**
 * Reads a team's scores typed as `10-3`: the dash separates the sets. What
 * is not a positive integer counts as zero.
 */
export function parseSetScores(text: string): number[] {
  if (!text.trim()) return [];
  return text.split(/[-–]/).map((piece) => {
    const value = Number.parseInt(piece.trim(), 10);
    return Number.isFinite(value) && value > 0 ? value : 0;
  });
}

/**
 * Pairs the scores of both teams, padding the shorter with zeros on the
 * right. `undefined` when neither has a score.
 */
export function pairStartScore(
  team1: readonly number[],
  team2: readonly number[],
): StartScore | undefined {
  const length = Math.max(team1.length, team2.length);
  if (!length) return undefined;
  const pad = (scores: readonly number[]) => [
    ...scores,
    ...Array<number>(length - scores.length).fill(0),
  ];
  return { team1: pad(team1), team2: pad(team2) };
}

/**
 * Reads a team's scores again as the file carries them: a list, or text
 * written by hand.
 */
export function readSetScores(value: unknown): number[] {
  if (typeof value === 'string') return parseSetScores(value);
  if (!Array.isArray(value)) return [];
  return value.map((item) => parseSetScores(String(item))[0] ?? 0);
}

/** Writes a team's scores as they are typed: `10-3`. */
export function formatSetScores(scores: readonly number[] | undefined): string {
  return (scores ?? []).join('-');
}

/** A team's side, which changes at each `SideSwitch`. */
export type Side = 'team1' | 'team2';

/** The state of the scoreboard at an instant of the edit. */
export type BoardState = {
  /** The team on the left at this instant. */
  left: Side;
  right: Side;
  leftScore: number;
  rightScore: number;
  finishedSets: SetScore[];
  setNumber: number;
};

/** The finished sets and the set in progress at the start, 0-0 without a starting score. */
function opening(start?: StartScore): {
  team1: number;
  team2: number;
  sets: SetScore[];
} {
  const count = Math.min(start?.team1.length ?? 0, start?.team2.length ?? 0);
  if (!start || !count) return { team1: 0, team2: 0, sets: [] };
  const sets = start.team1
    .slice(0, count - 1)
    .map((team1, index) => ({ team1, team2: start.team2[index] }));
  return { team1: start.team1[count - 1], team2: start.team2[count - 1], sets };
}

function startState(start?: StartScore): BoardState {
  const { team1, team2, sets } = opening(start);
  return {
    left: 'team1',
    right: 'team2',
    leftScore: team1,
    rightScore: team2,
    finishedSets: sets,
    setNumber: sets.length + 1,
  };
}

/**
 * State of the scoreboard before each point, in list order.
 *
 * Element `i` is what the scoreboard shows *during* point `i`: the score the
 * action starts with, like a real scoreboard during play. There is therefore
 * exactly one state per point: the last point's score is not in it,
 * `closingState` is there for that.
 *
 * One difference with the Python, on purpose: there, identical consecutive
 * states are merged, so as not to draw the same picture twice. Here one per
 * row is needed, since the score is shown next to each point. The content of
 * the states is the same on both sides.
 *
 * @param points the cut's points, in edit order
 * @param events the side switches and set ends, in rush frames
 * @param start the score when the recording starts, 0-0 without it
 * @returns one state per point
 */
export function buildStates(
  points: readonly ScoringPoint[],
  events: readonly ScoringEvent[],
  start?: StartScore,
): BoardState[] {
  const ordered = [...events].sort((a, b) => a.tc - b.tc);
  const states: BoardState[] = [];

  // Team 1 always starts on the left: the game's team1/team2 order carries
  // it, and the swap button changes it.
  let left: Side = 'team1';
  const initial = opening(start);
  let team1 = initial.team1;
  let team2 = initial.team2;
  const sets = initial.sets;
  let next = 0;

  const snapshot = (): BoardState => ({
    left,
    right: left === 'team1' ? 'team2' : 'team1',
    leftScore: left === 'team1' ? team1 : team2,
    rightScore: left === 'team1' ? team2 : team1,
    finishedSets: sets.map((set) => ({ ...set })),
    setNumber: sets.length + 1,
  });

  const applyUntil = (frame: number): void => {
    while (next < ordered.length && ordered[next].tc <= frame) {
      if (ordered[next].type === 'SideSwitch') {
        left = left === 'team1' ? 'team2' : 'team1';
      } else {
        sets.push({ team1, team2 });
        team1 = 0;
        team2 = 0;
      }
      next += 1;
    }
  };

  for (const point of points) {
    applyUntil(point.in);
    states.push(snapshot());

    if (point.point === 'left' || point.point === 'right') {
      const right: Side = left === 'team1' ? 'team2' : 'team1';
      const scorer: Side = point.point === 'left' ? left : right;
      if (scorer === 'team1') {
        team1 += 1;
      } else {
        team2 += 1;
      }
    }
  }

  return states;
}

/**
 * The events that count for the score, as the scoreboard reads them.
 *
 * A `Warning` or a false start are not: they show, they move neither the
 * sides nor the sets. Keeping only the two that count, here rather than in
 * each caller, keeps an oversight from flipping the sides on a warning.
 */
export function scoringEvents(
  events: readonly { type: string; tc: number }[],
): ScoringEvent[] {
  return events
    .filter(
      (event): event is ScoringEvent =>
        event.type === 'SideSwitch' || event.type === 'SetEnd',
    )
    .map((event) => ({ type: event.type, tc: event.tc }));
}

/**
 * The team that scores at each point, `null` when the point does not score.
 *
 * `left` and `right` are sides of the field, not teams: after a
 * `SideSwitch`, a `left` point goes to the other team. This list is the one
 * to read to colour a point by its team, and it is derived from
 * `buildStates` so that the sides rule is written only once.
 *
 * @param points the cut's points, in edit order
 * @param events the side switches and set ends, in rush frames
 * @returns one entry per point, in the same order
 */
export function scorers(
  points: readonly ScoringPoint[],
  events: readonly ScoringEvent[],
): (Side | null)[] {
  const states = buildStates(points, events);
  return points.map((point, index) => {
    const state = states[index];
    if (point.point === 'left') return state.left;
    if (point.point === 'right') return state.right;
    return null;
  });
}

/**
 * The score once all the points are counted.
 *
 * `buildStates` stops at the last point without counting its result,
 * because a scoreboard shows the score the action starts with. The final
 * score therefore appears nowhere in that list: it is what this function
 * returns. On the Python side, it is the state `hold_final` adds.
 */
export function closingState(
  points: readonly ScoringPoint[],
  events: readonly ScoringEvent[],
  start?: StartScore,
): BoardState {
  const last: ScoringPoint = { in: Number.POSITIVE_INFINITY };
  const states = buildStates([...points, last], events, start);
  return states[states.length - 1];
}

/**
 * The state of the scoreboard at a rush frame, as the render will show it.
 *
 * During a point, it is that point's scoreboard. Between two points, the
 * edit skips the gap: the next point's scoreboard is returned, that is the
 * score the video will restart with. After the last point, it is the final
 * score.
 *
 * @param points the cut's points, sorted by `in`
 * @param events the side switches and set ends
 * @param frame the rush frame looked at
 * @param start the score when the recording starts
 * @returns the scoreboard's state, or the starting state if the cut has no point
 */
export function stateAtFrame(
  points: readonly (ScoringPoint & { out: number })[],
  events: readonly ScoringEvent[],
  frame: number,
  start?: StartScore,
): BoardState {
  if (!points.length) return startState(start);

  const states = buildStates(points, events, start);

  let index = -1;
  points.forEach((point, rank) => {
    if (point.in <= frame) index = rank;
  });

  if (index < 0) return states[0];
  if (frame <= points[index].out) return states[index];
  return states[index + 1] ?? closingState(points, events, start);
}

/** State of the scoreboard before point `index`, bounded to the states available. */
export function stateAt(
  states: readonly BoardState[],
  index: number,
): BoardState {
  if (!states.length) return startState();
  const bounded = Math.min(Math.max(index, 0), states.length - 1);
  return states[bounded];
}

import { CardTake } from '../core/services/card.service';
import { Msg } from '../core/i18n/i18n.service';

/** Where an instant of the take falls: which chapter, and when in it. */
export interface Position {
  file: number;
  time: number;
}

/** The start of each chapter on the take's time. */
export function offsets(durations: number[]): number[] {
  let start = 0;
  return durations.map((d) => {
    const at = start;
    start += d;
    return at;
  });
}

/** The chapter, and the instant in it, of an instant of the take. */
export function locate(durations: number[], at: number): Position {
  const starts = offsets(durations);
  let file = 0;
  for (let i = 0; i < starts.length; i++) if (starts[i] <= at) file = i;
  return { file, time: Math.max(at - starts[file], 0) };
}

/** The timecode rate: a GoPro's, 59.94 frames per second. */
export const TAKE_FPS = 60000 / 1001;

/**
 * An instant as an `MM:SS:FF` timecode, like a game's page: minutes,
 * seconds and frame in the second (counted at 60 for 59.94). The minutes go
 * past 59 on a take of a whole day.
 */
export function timecode(seconds: number, fps = TAKE_FPS): string {
  if (!Number.isFinite(seconds) || seconds < 0) return '00:00:00';
  const nominal = Math.max(1, Math.round(fps));
  const frames = Math.floor(seconds * fps + 1e-6);
  const minutes = Math.floor(frames / nominal / 60);
  const secs = Math.floor(frames / nominal) % 60;
  const pad = (n: number) => n.toString().padStart(2, '0');
  return `${pad(minutes)}:${pad(secs)}:${pad(frames % nominal)}`;
}

/** Un timecode `MM:SS:FF` en secondes ; null si illisible. */
export function parseTimecode(text: string, fps = TAKE_FPS): number | null {
  const parts = text.trim().split(':');
  if (parts.length !== 3 || parts.some((p) => !/^\d+$/.test(p))) return null;
  const [minutes, secs, frames] = parts.map(Number);
  const nominal = Math.max(1, Math.round(fps));
  if (secs > 59 || frames >= nominal) return null;
  return (minutes * 60 + secs) * (nominal / fps) + frames / fps;
}

/** An `h:mm:ss` or `m:ss` duration in seconds; null if unreadable. */
export function parseClock(text: string): number | null {
  const parts = text.trim().split(':').map(Number);
  if (
    !parts.length ||
    parts.length > 3 ||
    parts.some((p) => !Number.isFinite(p))
  )
    return null;
  return parts.reduce((total, part) => total * 60 + part, 0);
}

/**
 * A game to create, as edited on the page. It starts `start` seconds into
 * the take `take` and ends `end` seconds into `endTake`: the same take, or a
 * following one when the camera was stopped and restarted.
 */
export interface Draft {
  key: string;
  take: number;
  proposal: number | null;
  start: number;
  end: number;
  endTake: number;
  /** The bounds the model proposed: what « reset » brings back. */
  proposed: { start: number; end: number } | null;
  field: number;
  day: number;
  /** The game of the day typed by hand; null: following the others. */
  gameNumber: number | null;
  team1: string | null;
  team2: string | null;
  winCondition: string;
  /** Already created: the game that came out of it. */
  game: string | null;
}

/**
 * The drafts of a take: one game per model proposal. A proposal going to
 * the end of the take may pass it by a few seconds (the model counts by
 * slices of 5 s): it is brought back inside.
 */
export function draftsOf(take: CardTake, field: number): Draft[] {
  const sent = take.durations.reduce<number>((sum, d) => sum + (d ?? 0), 0);
  const length = sent || take.duration || Infinity;
  return take.proposals.map((proposal) => {
    const start = Math.min(proposal.start, length);
    const end = Math.min(proposal.end, length);
    return {
      key: `p${proposal.pk}`,
      take: take.pk,
      proposal: proposal.pk,
      start,
      end,
      endTake: take.pk,
      proposed: { start, end },
      field: take.field_number ?? field,
      day: take.day_number,
      gameNumber: null,
      team1: null,
      team2: null,
      winCondition: '',
      game: proposal.game === null ? null : String(proposal.game),
    };
  });
}

/** What sets the order of a field's and day's games: take, then start. */
export interface Placed {
  take: number;
  takeOrder: number;
  start: number;
}

/**
 * The number of each draft in its day on its field: following the games
 * already in the tournament for that field and day, in filming order. A
 * number typed by hand is kept, and the following ones go on after it.
 */
export function gameNumbers(
  drafts: (Draft & Placed)[],
  existing: { field: number; day: number; game: number }[],
): Map<string, number> {
  const numbers = new Map<string, number>();
  const groups = new Map<string, (Draft & Placed)[]>();
  for (const draft of drafts.filter((d) => !d.game)) {
    const key = `${draft.field}-${draft.day}`;
    groups.set(key, [...(groups.get(key) ?? []), draft]);
  }
  for (const [key, group] of groups) {
    const [field, day] = key.split('-').map(Number);
    const highest = Math.max(
      0,
      ...existing
        .filter((g) => g.field === field && g.day === day)
        .map((g) => g.game),
    );
    let last = highest;
    for (const draft of group.sort(
      (a, b) => a.takeOrder - b.takeOrder || a.start - b.start,
    )) {
      last = draft.gameNumber ?? last + 1;
      numbers.set(draft.key, last);
    }
  }
  return numbers;
}

/** What a sheet must fix before creation, by part of the sheet. */
export interface Problem extends Msg {
  part: 'bounds' | 'number' | 'teams';
}

/** What the page knows around a sheet to judge it. */
export interface DraftContext {
  /** The duration of a take, in seconds. */
  length: (take: number) => number;
  /** An instant of a take on the time of the whole card, takes end to end. */
  at: (take: number, seconds: number) => number;
  /** The day of a take. */
  day: (take: number) => number;
  /** The other sheets not created yet, of all the takes. */
  others: Draft[];
  /** Its TTJGG number, and that of the other sheets. */
  number: (draft: Draft) => string;
  /** Le numero G de chaque fiche. */
  game: (draft: Draft) => number;
  /** The TTJGG numbers of the games already in the tournament. */
  taken: Set<string>;
}

/**
 * What keeps a game from being created: bounds outside their take or in the
 * wrong order, two days, an overlap with another game, a number incomplete
 * or already taken, twice the same team.
 */
export function problems(draft: Draft, context: DraftContext): Problem[] {
  const found: Problem[] = [];
  if (
    draft.start < 0 ||
    draft.start > context.length(draft.take) ||
    draft.end > context.length(draft.endTake) + 0.5
  ) {
    found.push({ part: 'bounds', key: 'validation.outOfTake' });
  }
  const from = (d: Draft) => context.at(d.take, d.start);
  const to = (d: Draft) => context.at(d.endTake, d.end);
  if (to(draft) <= from(draft)) {
    found.push({ part: 'bounds', key: 'validation.endBeforeStart' });
  }
  if (context.day(draft.take) !== context.day(draft.endTake)) {
    found.push({
      part: 'bounds',
      key: 'validation.twoDays',
    });
  }
  const overlap = context.others.find(
    (other) =>
      other.key !== draft.key &&
      from(other) < to(draft) &&
      from(draft) < to(other),
  );
  if (overlap) {
    found.push({
      part: 'bounds',
      key: 'validation.overlaps',
      params: { number: context.number(overlap) },
    });
  }
  if (draft.field < 1 || draft.day < 1 || context.game(draft) < 1) {
    found.push({
      part: 'number',
      key: 'validation.numbersAtLeastOne',
    });
  }
  const number = context.number(draft);
  if (context.taken.has(number)) {
    found.push({
      part: 'number',
      key: 'validation.numberTaken',
      params: { number },
    });
  } else if (
    context.others.some(
      (other) => other.key !== draft.key && context.number(other) === number,
    )
  ) {
    found.push({
      part: 'number',
      key: 'validation.numberTwice',
      params: { number },
    });
  }
  // A missing team is filled in later, on the game's page.
  if (draft.team1 && draft.team1 === draft.team2) {
    found.push({ part: 'teams', key: 'validation.sameTeams' });
  }
  return found;
}

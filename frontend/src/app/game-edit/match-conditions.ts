import { Msg } from '../core/i18n/i18n.service';
/** Les conditions de victoire courantes, en code court. */
export const WIN_CONDITIONS = ['1a8', '1a10', '2a5', '3a5', '3a7', '5a5'];

/**
 * All the conditions, those of the same family as the typed text first.
 *
 * The family is the number of sets: `3a` for `3a5` as for `3a7`. A condition
 * already chosen thus brings up its neighbours, and a start of typing
 * without `a` (`3`) counts as a prefix. Nothing is removed: a free condition
 * like `1a10+2v` brings up the `1a`, and each group keeps the order of
 * `WIN_CONDITIONS`.
 */
export function sortedWinConditions(typed: string): string[] {
  const text = typed.trim().toLowerCase();
  const prefix = /^\d+a/.exec(text)?.[0] ?? text;
  const matches = (option: string) =>
    prefix !== '' && option.startsWith(prefix);
  return [
    ...WIN_CONDITIONS.filter(matches),
    ...WIN_CONDITIONS.filter((option) => !matches(option)),
  ];
}

/**
 * The « no limit » time limit, in the list. The server keeps it as null, but
 * a `null` option empties a p-select instead of showing: the list goes
 * through 0.
 */
export const NO_TIME_LIMIT = 0;

/** Les conditions temporelles proposees, en minutes. */
export const TIME_LIMITS: readonly number[] = [25, 30, 35, NO_TIME_LIMIT];

/**
 * The time limit that usually goes with a win condition: a one-set game is
 * played against the clock, a game of several sets is not. `undefined` for
 * an unknown code: nothing is touched then.
 */
const DEFAULT_TIME_LIMIT: Record<string, number> = {
  '1a8': 25,
  '1a10': 35,
  '2a5': NO_TIME_LIMIT,
  '3a5': NO_TIME_LIMIT,
  '3a7': NO_TIME_LIMIT,
  '5a5': NO_TIME_LIMIT,
};

export function defaultTimeLimit(winCondition: string): number | undefined {
  return DEFAULT_TIME_LIMIT[winCondition.trim().toLowerCase()];
}

/** Libelle d'une condition temporelle, as a translation key and values. */
export function timeLimitLabel(minutes: number): Msg {
  return minutes === NO_TIME_LIMIT
    ? { key: 'conditions.noLimit' }
    : { key: 'conditions.minutes', params: { minutes } };
}

/** The list's value for what the server keeps. */
export function timeLimitFromServer(
  minutes: number | null | undefined,
): number {
  return minutes ?? NO_TIME_LIMIT;
}

/** What the server keeps for a list value. */
export function timeLimitToServer(minutes: number): number | null {
  return minutes === NO_TIME_LIMIT ? null : minutes;
}

/**
 * The win condition spelt out, for the opening card, from the short
 * condition `XaY` and the time limit:
 * `First to 10 points, or 35 minutes real time.`, `3 sets of 5 points.`
 *
 * Null when the short condition does not start with `XaY`: there is nothing
 * to say. What follows (`+2v`) is ignored.
 */
export function winConditionText(
  winCondition: string,
  minutes: number,
): string | null {
  const parts = /^(\d+)a(\d+)/.exec(winCondition.trim().toLowerCase());
  if (!parts) return null;
  const [, sets, points] = parts.map(Number);
  const rule =
    sets === 1
      ? `First to ${points} points`
      : `${sets} sets of ${points} points`;
  return minutes === NO_TIME_LIMIT
    ? `${rule}.`
    : `${rule}, or ${minutes} minutes real time.`;
}

/** The bounds of each part of the number, those of the server model. */
export const GAME_NUMBER_MAX = { field: 99, day: 9, game: 99 } as const;

/**
 * Reads a part of the number as it is typed. What is not an integer counts
 * as zero, and the value is brought back within its bounds.
 */
export function numberPart(value: unknown, max: number): number {
  const n = Number(value);
  if (!Number.isInteger(n) || n < 0) return 0;
  return Math.min(n, max);
}

/**
 * A game's number, TTJGG: the field and the game on two digits, the day on
 * one. It is what opens the name of its renders.
 */
export function gameNumber(
  field: unknown,
  day: unknown,
  game: unknown,
): string {
  const pad = (n: number) => String(n).padStart(2, '0');
  return (
    pad(numberPart(field, GAME_NUMBER_MAX.field)) +
    String(numberPart(day, GAME_NUMBER_MAX.day)) +
    pad(numberPart(game, GAME_NUMBER_MAX.game))
  );
}

/** What is needed of a team to name it. */
export interface NamedTeam {
  name?: string | null;
  short_name?: string | null;
}

/**
 * A game's name: `TTJGG team1 vs team2 condition`, like
 * `10208 Mannheim vs Leondiger 1a10+2v`.
 *
 * The teams go by their full name; a team without a full name keeps its
 * short name. A part the game does not have yet is left out rather than
 * left empty.
 */
export function gameName(
  number: string,
  team1: NamedTeam | null | undefined,
  team2: NamedTeam | null | undefined,
  winCondition: string | null | undefined,
): string {
  const label = (team: NamedTeam | null | undefined) =>
    (team?.name || team?.short_name || '').trim();
  const teams = [label(team1), label(team2)].filter(Boolean).join(' vs ');
  return [number, teams, (winCondition ?? '').trim()].filter(Boolean).join(' ');
}

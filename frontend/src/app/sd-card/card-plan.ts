import { Mp4Info } from './mp4-index';

/** What a GoPro file name says: the take and the chapter. */
export interface GoProName {
  take: number;
  chapter: string;
}

const MODERN = /^G[HX]([0-9A-Z]{2})(\d{4})\.MP4$/i;
const FIRST_CHAPTER = /^GOPR(\d{4})\.MP4$/i;
const LATER_CHAPTER = /^GP(\d{2})(\d{4})\.MP4$/i;

/** Lit un nom GoPro (HERO6+ : `GX011167` ; HERO5- : `GOPR1167`, `GP011167`). */
export function goproName(name: string): GoProName | null {
  let match = MODERN.exec(name);
  if (match) return { take: Number(match[2]), chapter: match[1].toUpperCase() };
  match = FIRST_CHAPTER.exec(name);
  if (match) return { take: Number(match[1]), chapter: '00' };
  match = LATER_CHAPTER.exec(name);
  if (match) return { take: Number(match[2]), chapter: match[1] };
  return null;
}

/** A camera video: MP4 or MOV, not a hidden file nor a `.LRV`. */
export function isCameraVideo(name: string): boolean {
  return !name.startsWith('.') && /\.(mp4|mov)$/i.test(name);
}

/**
 * The name of the low-resolution copy a GoPro writes next to a video:
 * `GX011167.MP4` -> `GL011167.LRV` (HERO6+), `GOPR1167.MP4` -> `GOPR1167.LRV`.
 */
export function lrvName(name: string): string {
  const base = name.replace(/\.[^.]+$/, '');
  return `${/^G[HX]/i.test(base) ? `GL${base.slice(2)}` : base}.LRV`.toUpperCase();
}

/** A file of the card and what its index says of it. */
export interface CardFile {
  file: File;
  info: Mp4Info;
  /** Its low-resolution copy on the card, when there is one. */
  lrv?: File | null;
}

/** A take: its chapters in order, and what they make together. */
export interface Take {
  take: string;
  files: CardFile[];
  recordedAt: Date | null;
  duration: number;
  size: number;
}

/**
 * Groups a card's videos into takes: a GoPro's chapters by take number,
 * each file of another camera apart. The takes are in the order they were
 * filmed.
 */
export function groupTakes(files: CardFile[]): Take[] {
  const byTake = new Map<string, CardFile[]>();
  for (const file of files) {
    const parsed = goproName(file.file.name);
    const key = parsed
      ? String(parsed.take).padStart(4, '0')
      : file.file.name.replace(/\.[^.]+$/, '');
    byTake.set(key, [...(byTake.get(key) ?? []), file]);
  }
  const takes = [...byTake.entries()].map(([take, chapters]): Take => {
    chapters.sort((a, b) =>
      (goproName(a.file.name)?.chapter ?? a.file.name).localeCompare(
        goproName(b.file.name)?.chapter ?? b.file.name,
      ),
    );
    const times = chapters
      .map((c) => c.info.createdAt?.getTime())
      .filter((t): t is number => t !== undefined);
    return {
      take,
      files: chapters,
      recordedAt: times.length ? new Date(Math.min(...times)) : null,
      duration: chapters.reduce((s, c) => s + (c.info.duration ?? 0), 0),
      size: chapters.reduce((s, c) => s + c.file.size, 0),
    };
  });
  return takes.sort(
    (a, b) =>
      (a.recordedAt?.getTime() ?? Infinity) -
        (b.recordedAt?.getTime() ?? Infinity) || a.take.localeCompare(b.take),
  );
}

const DAY = 86_400_000;

/** The calendar day (UTC midnight) of a date written as UTC. */
function calendarDay(date: Date): number {
  return Date.UTC(date.getUTCFullYear(), date.getUTCMonth(), date.getUTCDate());
}

/** The camera time once corrected by `offset` seconds. */
export function corrected(date: Date, offset: number): Date {
  return new Date(date.getTime() + offset * 1000);
}

/**
 * The tournament day of a take: 1 for the day of `tournamentDate`
 * (`YYYY-MM-DD`), 0 when unknown or when it falls before.
 */
export function dayNumber(
  recordedAt: Date | null,
  offset: number,
  tournamentDate: string,
): number {
  if (!recordedAt || !tournamentDate) return 0;
  const first = Date.parse(`${tournamentDate}T00:00:00Z`);
  const day = Math.floor(
    (calendarDay(corrected(recordedAt, offset)) - first) / DAY,
  );
  return day >= 0 ? day + 1 : 0;
}

/** Beyond this, a clock is probably wrong: a tournament is short. */
export const MAX_TOURNAMENT_DAYS = 4;

/**
 * Un decalage d'horloge a proposer, en secondes, quand la premiere prise ne
 * tombe pas dans les jours du tournoi : des jours entiers, qui la ramenent
 * au premier jour en gardant son heure. Null quand l'horloge semble juste.
 */
export function suggestedOffset(
  takes: Take[],
  tournamentDate: string,
): number | null {
  const first = takes.find((take) => take.recordedAt)?.recordedAt;
  if (!first || !tournamentDate) return null;
  const day = dayNumber(first, 0, tournamentDate);
  if (day >= 1 && day <= MAX_TOURNAMENT_DAYS) return null;
  return (
    (Date.parse(`${tournamentDate}T00:00:00Z`) - calendarDay(first)) / 1000
  );
}

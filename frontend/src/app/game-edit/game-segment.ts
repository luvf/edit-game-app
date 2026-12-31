import { Msg } from '../core/i18n/i18n.service';

/** A duration as `h:mm:ss`, or `m:ss` under the hour. */
export function clock(seconds: number): string {
  const whole = Math.max(Math.round(seconds), 0);
  const h = Math.floor(whole / 3600);
  const m = Math.floor((whole % 3600) / 60);
  const s = String(whole % 60).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${s}` : `${m}:${s}`;
}

/**
 * Where the game sits in its rushes, in words; null for a game that takes
 * its files whole.
 */
export function segmentLabel(game: {
  files?: unknown;
  source_start?: number;
  source_end?: number | null;
}): Msg | null {
  const files = Array.isArray(game.files) ? game.files.map(String) : [];
  const start = game.source_start ?? 0;
  const end = game.source_end ?? null;
  if (!files.length || (start <= 0 && end === null)) return null;
  const last = files[files.length - 1];
  return end === null
    ? {
        key: 'segment.toEnd',
        params: { start: clock(start), first: files[0], last },
      }
    : {
        key: 'segment.between',
        params: { start: clock(start), first: files[0], end: clock(end), last },
      };
}

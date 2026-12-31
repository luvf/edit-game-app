import { VideoFiles, VideoQuality } from '../../../core/models/models';

/**
 * Taille de l'image dont la miniature est tiree : le back redimensionne la
 * frame a 1920 de large. Le cadrage s'exprime dans cet espace.
 */
export const FRAME_WIDTH = 1920;
export const FRAME_HEIGHT = 1080;
/** Width taken by the tournament band, left of the thumbnail. */
export const OVERLAY_WIDTH = 600;
export const MIN_ZOOM = 1;
export const MAX_ZOOM = 5;

/**
 * Qualities the browser is likely to play, from the most faithful to the
 * lightest. The high one is HEVC when rendered on GPU, and Firefox under
 * Linux does not play it: it comes last, after H.264 and AV1.
 */
const PLAYBACK_PREFERENCE: VideoQuality[] = [
  'youtube',
  'high_av1',
  'medium_av1',
  'low_av1',
  'low',
  'medium',
  'high',
];

/**
 * Order in which to try a render's files.
 *
 * The file the back extracts the frame from first: it is exactly the picture
 * that will be published. Then the other files of the same render, which
 * share its timeline: a position in seconds points at the same picture
 * there. The player moves to the next when the browser refuses a codec.
 */
export function playbackOrder(
  files: VideoFiles,
  sourceQuality: string | null,
): VideoQuality[] {
  const available = Object.keys(files) as VideoQuality[];
  const order: VideoQuality[] = [];
  if (sourceQuality && available.includes(sourceQuality as VideoQuality)) {
    order.push(sourceQuality as VideoQuality);
  }
  for (const quality of PLAYBACK_PREFERENCE) {
    if (available.includes(quality) && !order.includes(quality)) {
      order.push(quality);
    }
  }
  return order;
}

export interface CropRect {
  x: number;
  y: number;
  w: number;
  h: number;
}

const clamp = (value: number, low: number, high: number) =>
  Math.min(high, Math.max(low, value));

export function clampZoom(zoom: number): number {
  return clamp(zoom || MIN_ZOOM, MIN_ZOOM, MAX_ZOOM);
}

/**
 * Rectangle de cadrage, en pixels de l'image, pour des offsets normalises.
 *
 * Le rectangle a la proportion de la miniature privee de son bandeau ; les
 * offsets (0..1) le placent entre les deux bords de l'image.
 */
export function cropRect(
  xOffset: number,
  yOffset: number,
  zoom: number,
): CropRect {
  const z = clampZoom(zoom);
  const w = (FRAME_WIDTH - OVERLAY_WIDTH) / z;
  const h = FRAME_HEIGHT / z;
  return {
    x: xOffset * (FRAME_WIDTH - w),
    y: yOffset * (FRAME_HEIGHT - h),
    w,
    h,
  };
}

/**
 * Normalised offsets that put the framing's top-left corner at (x, y), the
 * rectangle staying entirely in the picture.
 */
export function offsetsFromTopLeft(
  x: number,
  y: number,
  zoom: number,
): { xOffset: number; yOffset: number } {
  const { w, h } = cropRect(0, 0, zoom);
  const spanX = FRAME_WIDTH - w;
  const spanY = FRAME_HEIGHT - h;
  return {
    xOffset: spanX > 0 ? clamp(x / spanX, 0, 1) : 0,
    yOffset: spanY > 0 ? clamp(y / spanY, 0, 1) : 0,
  };
}

/**
 * Zoom by a factor around a point of the picture: the point stays under the
 * cursor. Returns the new zoom and the offsets that go with it.
 */
export function zoomAround(
  current: { xOffset: number; yOffset: number; zoom: number },
  factor: number,
  pointX: number,
  pointY: number,
): { xOffset: number; yOffset: number; zoom: number } {
  const before = cropRect(current.xOffset, current.yOffset, current.zoom);
  const zoom = clampZoom(current.zoom * factor);
  const ax = before.w ? (pointX - before.x) / before.w : 0.5;
  const ay = before.h ? (pointY - before.y) / before.h : 0.5;
  const after = cropRect(0, 0, zoom);
  return {
    zoom,
    ...offsetsFromTopLeft(pointX - ax * after.w, pointY - ay * after.h, zoom),
  };
}

/** Readable position: minutes, seconds and frame in the second. */
export function formatPosition(seconds: number, fps: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return '00:00.00';
  const nominal = Math.max(1, Math.round(fps));
  const whole = Math.floor(seconds);
  const frame = Math.floor((seconds - whole) * fps) % nominal;
  const minutes = Math.floor(whole / 60);
  const pad = (n: number) => n.toString().padStart(2, '0');
  return `${pad(minutes)}:${pad(whole % 60)}.${pad(frame)}`;
}

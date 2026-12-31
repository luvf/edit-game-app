/**
 * The frames of a take the splitting model looks at, read in the browser:
 * every `STEP` seconds, two frames a tenth of a second apart (the first for
 * the picture, both together for the motion), reduced to 448x252. These are
 * the instants the analysis lane would read in the files
 * (`game_autoedit/splitter.py`).
 *
 * A file's index says where each frame is: for an instant, the nearest
 * keyframe and the few following ones are read (a *run*).
 *
 * - `lrv`, by default: in a GoPro's low-resolution copy (`.LRV`, H.264
 *   768x432), decoded by the processor with WebCodecs; two small JPEGs per
 *   instant go to the server. A file without `.LRV`, or whose decoding
 *   gives up, moves to the next method.
 * - `lrv-server`: the `.LRV` run, sent as it is; the server decodes it with
 *   ffmpeg (~0.2 MB per instant).
 * - `index`: the run of the file itself, sent as it is; the server decodes
 *   it with ffmpeg, as it would read the file (~1.5 MB per instant in
 *   1080p).
 *
 * Decoding by the graphics card and a `<video>` player were tried: the first
 * gives black frames in Chromium under X11 with the NVIDIA driver, the second
 * is slow; they are not kept.
 */
import { readVideoTrack, VideoTrack } from './mp4-samples';

/** Secondes entre deux instants. */
export const STEP = 5;
/** L'ecart entre les deux images d'un instant, en secondes. */
export const PAIR_GAP = 0.1;
/**
 * The lane reads an instant with ffmpeg (`-ss` then `fps=10`): the first
 * frame it keeps is shown 1/30 s after the keyframe (the 2nd at 60 fps, the
 * 1st at 30 fps). The training caches were read this way: do the same.
 */
export const LANE_SHIFT = 1 / 30;
export const FRAME_WIDTH = 448;
export const FRAME_HEIGHT = 252;
/** An instant of the take: its rank, its file, and when in that file. */
export interface Sample {
  row: number;
  file: number;
  at: number;
}

/**
 * The instants of a take, chapters end to end: one every `STEP` seconds.
 * Too close to the end of a chapter to fit its two frames, an instant is
 * read a little earlier.
 */
export function sampleTimes(durations: number[]): Sample[] {
  const total = durations.reduce((sum, d) => sum + d, 0);
  const samples: Sample[] = [];
  let file = 0;
  let start = 0;
  for (let row = 0; row * STEP < total; row++) {
    const t = row * STEP;
    while (file < durations.length - 1 && t >= start + durations[file]) {
      start += durations[file];
      file += 1;
    }
    const last = Math.max(durations[file] - 2 * PAIR_GAP, 0);
    samples.push({ row, file, at: Math.min(t - start, last) });
  }
  return samples;
}

/** Reads the two frames of an instant of a file, null when they are missing. */
interface PairReader {
  read(at: number): Promise<[Blob, Blob] | null>;
  close(): void;
  /** The decoder gave up: the rest of the file goes through another method. */
  broken?: () => boolean;
}

/**
 * An all-black frame: what, in some browsers, a frame decoded by the
 * graphics card and drawn into a canvas gives.
 */
function isBlack(
  context: CanvasRenderingContext2D | OffscreenCanvasRenderingContext2D,
): boolean {
  const { data } = context.getImageData(0, 0, FRAME_WIDTH, FRAME_HEIGHT);
  for (let i = 0; i < data.length; i += 4 * 97) {
    if (data[i] > 12 || data[i + 1] > 12 || data[i + 2] > 12) return false;
  }
  return true;
}

/** A 448x252 canvas that renders a frame as JPEG. */
function makeCanvas(): {
  draw: (source: CanvasImageSource) => Promise<Blob | null>;
} {
  if (typeof OffscreenCanvas !== 'undefined') {
    const canvas = new OffscreenCanvas(FRAME_WIDTH, FRAME_HEIGHT);
    const context = canvas.getContext('2d', { willReadFrequently: true });
    if (context) {
      context.imageSmoothingQuality = 'high';
      return {
        draw: async (source) => {
          context.drawImage(source, 0, 0, FRAME_WIDTH, FRAME_HEIGHT);
          if (isBlack(context)) return null;
          return canvas.convertToBlob({ type: 'image/jpeg', quality: 0.9 });
        },
      };
    }
  }
  const canvas = document.createElement('canvas');
  canvas.width = FRAME_WIDTH;
  canvas.height = FRAME_HEIGHT;
  const context = canvas.getContext('2d', { willReadFrequently: true });
  if (!context) throw new Error('No 2D canvas in this browser.');
  context.imageSmoothingQuality = 'high';
  return {
    draw: (source) => {
      context.drawImage(source, 0, 0, FRAME_WIDTH, FRAME_HEIGHT);
      if (isBlack(context)) return Promise.resolve(null);
      return new Promise((resolve) =>
        canvas.toBlob((blob) => resolve(blob), 'image/jpeg', 0.9),
      );
    },
  };
}

/** The keyframe shown nearest to `at` (in track units). */
export function nearestKey(track: VideoTrack, at: number): number {
  let low = 0;
  let high = track.keys.length - 1;
  while (low < high) {
    const mid = (low + high + 1) >> 1;
    if (track.pts[track.keys[mid]] <= at) low = mid;
    else high = mid - 1;
  }
  const next = track.keys[low + 1];
  const here = track.keys[low];
  return next !== undefined &&
    Math.abs(track.pts[next] - at) < Math.abs(track.pts[here] - at)
    ? next
    : here;
}

/**
 * The frames of an instant, in decoding order: the keyframe nearest to `at`
 * (a GoPro puts one per second), then the following ones up to the one
 * shown `LANE_SHIFT + gap` seconds after it.
 */
export function decodeRun(
  track: VideoTrack,
  at: number,
  gap: number,
): number[] {
  const key = nearestKey(track, at * track.timescale);
  const until = track.pts[key] + (LANE_SHIFT + gap) * track.timescale;
  const run = [key];
  for (let i = key + 1; i < track.dts.length && run.length < 240; i++) {
    run.push(i);
    if (track.pts[i] >= until) break;
  }
  return run;
}

/** What an instant sends: its frames as they are, and which to read. */
export interface Run {
  sizes: number[];
  /** The two frames read, counted in the run's display order. */
  a: number;
  b: number;
  data: Blob;
}

/**
 * The frames of a run to read, like the lane: the first at `LANE_SHIFT`
 * from the keyframe, and the nearest to `gap` seconds after it.
 */
export function picks(
  track: VideoTrack,
  run: number[],
  gap: number,
): [number, number] {
  const order = [...run].sort((x, y) => track.pts[x] - track.pts[y]);
  const scale = track.timescale;
  const shifted = track.pts[run[0]] + (LANE_SHIFT - 0.001) * scale;
  let a = order.findIndex((i) => track.pts[i] >= shifted);
  if (a < 0) a = order.length - 1;
  const target = track.pts[order[a]] + gap * scale;
  let b = a + 1;
  for (let k = a + 1; k < order.length; k++) {
    if (
      Math.abs(track.pts[order[k]] - target) <
      Math.abs(track.pts[order[b]] - target)
    ) {
      b = k;
    }
  }
  return [a, b];
}

/** A decoder failing this many times in a row is given up. */
const MAX_DECODE_FAILURES = 3;

/**
 * Decodes an instant's frames in the browser, with WebCodecs (the graphics
 * card when the browser knows how to use it); null when the browser does not
 * decode this format.
 */
/** A decoder call not answering within this time is given up, in ms. */
const DECODER_TIMEOUT = 8000;

/** Rejects if `promise` does not resolve in time. */
function withTimeout<T>(promise: Promise<T>, ms: number): Promise<T> {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('timeout')), ms);
    promise.then(
      (value) => {
        clearTimeout(timer);
        resolve(value);
      },
      (error: unknown) => {
        clearTimeout(timer);
        reject(error instanceof Error ? error : new Error(String(error)));
      },
    );
  });
}

/**
 * Decodes the instants of a small video (a `.LRV`) by the processor, with
 * WebCodecs; null when the browser cannot.
 */
async function lrvReader(file: File): Promise<PairReader | null> {
  if (typeof VideoDecoder === 'undefined') return null;
  const track = await readVideoTrack(file);
  if (!track || !track.keys.length) return null;
  const config: VideoDecoderConfig = {
    codec: track.codec,
    description: track.description,
    codedWidth: track.width,
    codedHeight: track.height,
    // The processor decodes a 768x432 easily, and its frame always reads
    // back; the graphics card's sometimes comes out black.
    hardwareAcceleration: 'prefer-software',
    optimizeForLatency: true,
  };
  try {
    const support = await withTimeout(
      VideoDecoder.isConfigSupported(config),
      DECODER_TIMEOUT,
    );
    if (!support.supported) return null;
  } catch {
    return null;
  }
  const canvas = makeCanvas();
  /** The two frames wanted, by display moment; the others are closed. */
  let wanted = new Map<number, VideoFrame | null>();
  let decoded = 0;
  let decoder: VideoDecoder | null = null;
  let failures = 0;
  const release = () => {
    for (const frame of wanted.values()) frame?.close();
    wanted = new Map();
  };
  const open = () => {
    const made = new VideoDecoder({
      // A graphics card only has a few buffers: a frame kept blocks the
      // decoding. Only the two that serve are kept.
      output: (frame) => {
        decoded += 1;
        if (wanted.has(frame.timestamp) && !wanted.get(frame.timestamp)) {
          wanted.set(frame.timestamp, frame);
        } else {
          frame.close();
        }
      },
      error: () => undefined,
    });
    made.configure(config);
    return made;
  };
  const stamp = (i: number) =>
    Math.round((track.pts[i] / track.timescale) * 1e6);
  return {
    read: async (at) => {
      const run = decodeRun(track, at, PAIR_GAP);
      const [a, b] = picks(track, run, PAIR_GAP);
      if (a === b) return null;
      const order = [...run].sort((x, y) => track.pts[x] - track.pts[y]);
      const first = stamp(order[a]);
      const second = stamp(order[b]);
      const start = track.offsets[run[0]];
      let end = start;
      for (const i of run) {
        end = Math.max(end, track.offsets[i] + track.sizes[i]);
      }
      try {
        const data = new Uint8Array(await file.slice(start, end).arrayBuffer());
        if (!decoder || decoder.state === 'closed') decoder = open();
        wanted = new Map([
          [first, null],
          [second, null],
        ]);
        decoded = 0;
        for (const [n, i] of run.entries()) {
          const offset = track.offsets[i] - start;
          decoder.decode(
            new EncodedVideoChunk({
              type: n === 0 ? 'key' : 'delta',
              timestamp: stamp(i),
              data: data.subarray(offset, offset + track.sizes[i]),
            }),
          );
        }
        await withTimeout(decoder.flush(), DECODER_TIMEOUT);
        const a1 = wanted.get(first);
        const b1 = wanted.get(second);
        if (decoded !== run.length || !a1 || !b1) throw new Error('images');
        const jpegs = [await canvas.draw(a1), await canvas.draw(b1)];
        if (!jpegs[0] || !jpegs[1]) throw new Error('jpeg');
        failures = 0;
        return [jpegs[0], jpegs[1]];
      } catch (error) {
        // A stuck decoder will not answer again: move on.
        failures =
          error instanceof Error && error.message === 'timeout'
            ? MAX_DECODE_FAILURES
            : failures + 1;
        if (decoder && decoder.state !== 'closed') decoder.close();
        decoder = null;
        return null;
      } finally {
        release();
      }
    },
    close: () => {
      release();
      if (decoder && decoder.state !== 'closed') decoder.close();
    },
    broken: () => failures >= MAX_DECODE_FAILURES,
  };
}

/** Reads the frame runs of a file in its index; null without an index. */
async function rawReader(file: File): Promise<RawReader | null> {
  const track = await readVideoTrack(file);
  if (!track || !track.keys.length) return null;
  const codec = /^(hvc1|hev1)/.test(track.codec)
    ? 'hevc'
    : /^(avc1|avc3)/.test(track.codec)
      ? 'h264'
      : null;
  if (!codec) return null;
  let config = '';
  for (const byte of track.description) config += String.fromCharCode(byte);
  return {
    codec,
    config: btoa(config),
    read: async (at) => {
      const run = decodeRun(track, at, PAIR_GAP);
      const [a, b] = picks(track, run, PAIR_GAP);
      if (a === b) return null;
      const parts = run.map((i) => {
        const offset = track.offsets[i];
        return file.slice(offset, offset + track.sizes[i]);
      });
      return {
        sizes: run.map((i) => track.sizes[i]),
        a,
        b,
        data: new Blob(parts),
      };
    },
  };
}

/** Reads a file's runs: its codec, its configuration, its instants. */
interface RawReader {
  codec: 'hevc' | 'h264';
  /** Le bloc hvcC/avcC, en base64. */
  config: string;
  read(at: number): Promise<Run | null>;
}

/** A batch ready to go: raw runs, or pairs of JPEGs. */
export type Batch =
  | {
      kind: 'runs';
      codec: 'hevc' | 'h264';
      config: string;
      rows: number[];
      runs: Run[];
    }
  | { kind: 'jpeg'; rows: number[]; frames: Blob[] };

/** What is done with the batches: send them. */
export type BatchSink = (batch: Batch) => Promise<void>;

/**
 * How a take is read: its `.LRV` decoded here (`lrv`) or sent raw to the
 * server (`lrv-server`), or the raw video (`index`).
 */
export type ReadMethod = 'lrv' | 'lrv-server' | 'index';

/** Les methodes, en clair. */
export const METHOD_NAMES: Record<ReadMethod, string> = {
  lrv: 'sdCard.method.lrv',
  'lrv-server': 'sdCard.method.lrvServer',
  index: 'sdCard.method.index',
};

/**
 * Reads the instants of a take and passes them by batches to `sink`. An
 * unreadable instant is skipped: the server replaces it with the previous one.
 *
 * Throws: when a file's index is unreadable.
 */
export async function sampleTake(
  files: File[],
  durations: number[],
  sink: BatchSink,
  /** The low-resolution copy of each file (a GoPro's `.LRV`). */
  lrvs: (File | null)[],
  options: {
    batch?: number;
    progress?: (done: number, total: number, method: ReadMethod) => void;
    cancelled?: () => boolean;
    /** `lrv` and `lrv-server` move to `index` for a file without `.LRV`. */
    method?: ReadMethod;
  } = {},
): Promise<void> {
  const preferred = options.method ?? 'lrv';
  const size = options.batch ?? 32;
  const samples = sampleTimes(durations);
  let pending: Batch | null = null;
  // A batch goes while the next is read; never more than two on the way.
  let sending: Promise<void> = Promise.resolve();
  const flush = async () => {
    const batch = pending;
    pending = null;
    if (!batch || !batch.rows.length) return;
    await sending;
    sending = sink(batch);
  };

  let raw: RawReader | null = null;
  let lrv: PairReader | null = null;
  let method: ReadMethod = preferred;
  let loaded = -1;
  const toRaw = async (
    file: File,
    as: ReadMethod = 'index',
  ): Promise<RawReader> => {
    lrv?.close();
    lrv = null;
    method = as;
    const reader = await rawReader(file);
    if (!reader) throw new Error(`unreadable index: ${file.name}`);
    return reader;
  };
  try {
    for (const [done, sample] of samples.entries()) {
      if (options.cancelled?.()) return;
      const file = files[sample.file];
      if (sample.file !== loaded) {
        await flush();
        lrv?.close();
        lrv = null;
        raw = null;
        loaded = sample.file;
        const copy = lrvs[sample.file];
        if (preferred === 'lrv' && copy) {
          lrv = await lrvReader(copy);
          method = 'lrv';
        }
        if (preferred === 'lrv-server' && copy) {
          raw = await toRaw(copy, 'lrv-server');
        } else if (!lrv) {
          raw = await toRaw(file);
        }
      } else if (lrv?.broken?.()) {
        // Decoding the .LRV gave up on the way: the rest of the file goes raw.
        await flush();
        raw = await toRaw(file);
      }
      if (raw) {
        const run = await raw.read(sample.at);
        if (run) {
          if (pending?.kind !== 'runs') {
            await flush();
            pending = {
              kind: 'runs',
              codec: raw.codec,
              config: raw.config,
              rows: [],
              runs: [],
            };
          }
          pending.rows.push(sample.row);
          pending.runs.push(run);
        }
      } else if (lrv) {
        const pair = await lrv.read(sample.at);
        if (pair) {
          if (pending?.kind !== 'jpeg') {
            await flush();
            pending = { kind: 'jpeg', rows: [], frames: [] };
          }
          pending.rows.push(sample.row);
          pending.frames.push(...pair);
        }
      }
      if ((pending?.rows.length ?? 0) >= size) await flush();
      options.progress?.(done + 1, samples.length, method);
    }
    await flush();
    await sending;
  } finally {
    lrv?.close();
  }
}

/**
 * The frame table of an MP4's video track, read in its index: where each
 * frame is in the file, when it is shown, which are keyframes. Enough to
 * decode a few frames with WebCodecs without reading the rest of the file.
 */
import { bytes, children, findIndex, MAX_INDEX, type } from './mp4-index';

/** The video track of a file, ready for a `VideoDecoder`. */
export interface VideoTrack {
  /** La chaine de codec WebCodecs : `hvc1.1.6.L153.B0`, `avc1.64002a`. */
  codec: string;
  /** The content of the `hvcC`/`avcC` box. */
  description: Uint8Array;
  width: number;
  height: number;
  timescale: number;
  /** Par image, dans l'ordre de decodage. */
  offsets: number[];
  sizes: number[];
  /** The display moment, in `timescale` units, since the first frame. */
  pts: number[];
  dts: number[];
  /** The keyframes, by rank in decoding order, ascending. */
  keys: number[];
}

type Box = { type: string; start: number; size: number };

function find(view: DataView, box: Box, path: string[]): Box | null {
  let current: Box | null = box;
  for (const name of path) {
    if (!current) return null;
    current =
      children(view, current.start, current.start + current.size).find(
        (child) => child.type === name,
      ) ?? null;
  }
  return current;
}

/** The fields of a « full » box (version, flags): its useful start. */
const FULL = 4;

function hex(value: number): string {
  return value.toString(16).toUpperCase();
}

/** The codec string of an HEVC track, as mp4box.js builds it. */
export function hevcCodec(fourcc: string, hvcC: Uint8Array): string {
  const space = hvcC[1] >> 6;
  const tier = (hvcC[1] >> 5) & 1;
  const profile = hvcC[1] & 0x1f;
  let flags =
    ((hvcC[2] << 24) | (hvcC[3] << 16) | (hvcC[4] << 8) | hvcC[5]) >>> 0;
  let reversed = 0;
  for (let i = 0; i < 32; i++) {
    reversed = ((reversed << 1) | (flags & 1)) >>> 0;
    flags >>>= 1;
  }
  const constraints = Array.from(hvcC.subarray(6, 12));
  while (constraints.length && constraints[constraints.length - 1] === 0) {
    constraints.pop();
  }
  return [
    fourcc,
    `${['', 'A', 'B', 'C'][space]}${profile}`,
    hex(reversed),
    `${tier ? 'H' : 'L'}${hvcC[12]}`,
    ...constraints.map(hex),
  ].join('.');
}

/** The codec string of an H.264 track. */
export function avcCodec(fourcc: string, avcC: Uint8Array): string {
  return `${fourcc}.${[avcC[1], avcC[2], avcC[3]]
    .map((b) => b.toString(16).padStart(2, '0'))
    .join('')}`;
}

/** Reads an MP4's video track; null when it has no readable one. */
export async function readVideoTrack(file: Blob): Promise<VideoTrack | null> {
  const found = await findIndex(file);
  if (!found || found[1] > MAX_INDEX) return null;
  const [start, size] = found;
  const view = await bytes(file, start, start + size);
  const traks = children(view, 0, view.byteLength).filter(
    (box) => box.type === 'trak',
  );
  for (const trak of traks) {
    const hdlr = find(view, trak, ['mdia', 'hdlr']);
    if (!hdlr || type(view, hdlr.start + FULL + 4) !== 'vide') continue;
    const mdhd = find(view, trak, ['mdia', 'mdhd']);
    const stbl = find(view, trak, ['mdia', 'minf', 'stbl']);
    if (!mdhd || !stbl) continue;
    const version = view.getUint8(mdhd.start);
    const timescale = view.getUint32(mdhd.start + FULL + (version ? 16 : 8));
    const track = readTable(view, stbl, timescale);
    if (track) return track;
  }
  return null;
}

function readTable(
  view: DataView,
  stbl: Box,
  timescale: number,
): VideoTrack | null {
  const box = (name: string) => find(view, stbl, [name]);
  const stsd = box('stsd');
  const stsz = box('stsz');
  const stsc = box('stsc');
  const stts = box('stts');
  const chunks = box('stco') ?? box('co64');
  if (!stsd || !stsz || !stsc || !stts || !chunks) return null;

  // The codec description: the first entry of `stsd`.
  const entry = stsd.start + FULL + 4;
  const fourcc = type(view, entry + 4);
  const width = view.getUint16(entry + 8 + 24);
  const height = view.getUint16(entry + 8 + 26);
  const entrySize = view.getUint32(entry);
  const config = children(view, entry + 8 + 78, entry + entrySize).find(
    (child) => child.type === 'hvcC' || child.type === 'avcC',
  );
  if (!config) return null;
  const description = new Uint8Array(
    view.buffer.slice(
      view.byteOffset + config.start,
      view.byteOffset + config.start + config.size,
    ),
  );
  const codec =
    config.type === 'hvcC'
      ? hevcCodec(fourcc, description)
      : avcCodec(fourcc, description);

  // Les tailles.
  const fixed = view.getUint32(stsz.start + FULL);
  const count = view.getUint32(stsz.start + FULL + 4);
  const sizes = new Array<number>(count);
  for (let i = 0; i < count; i++) {
    sizes[i] = fixed || view.getUint32(stsz.start + FULL + 8 + 4 * i);
  }

  // The chunks, then the frames of each.
  const wide = chunks.type === 'co64';
  const chunkCount = view.getUint32(chunks.start + FULL);
  const chunkOffsets = new Array<number>(chunkCount);
  for (let i = 0; i < chunkCount; i++) {
    chunkOffsets[i] = wide
      ? Number(view.getBigUint64(chunks.start + FULL + 4 + 8 * i))
      : view.getUint32(chunks.start + FULL + 4 + 4 * i);
  }
  const runs = view.getUint32(stsc.start + FULL);
  const offsets = new Array<number>(count);
  let sample = 0;
  for (let r = 0; r < runs; r++) {
    const at = stsc.start + FULL + 4 + 12 * r;
    const first = view.getUint32(at) - 1;
    const perChunk = view.getUint32(at + 4);
    const last =
      r + 1 < runs ? view.getUint32(at + 12) - 1 : chunkOffsets.length;
    for (let chunk = first; chunk < last && sample < count; chunk++) {
      let offset = chunkOffsets[chunk];
      for (let k = 0; k < perChunk && sample < count; k++) {
        offsets[sample] = offset;
        offset += sizes[sample];
        sample++;
      }
    }
  }

  // The times: decoding, then display.
  const dts = new Array<number>(count);
  let time = 0;
  sample = 0;
  const timeRuns = view.getUint32(stts.start + FULL);
  for (let r = 0; r < timeRuns; r++) {
    const n = view.getUint32(stts.start + FULL + 4 + 8 * r);
    const delta = view.getUint32(stts.start + FULL + 8 + 8 * r);
    for (let k = 0; k < n && sample < count; k++) {
      dts[sample++] = time;
      time += delta;
    }
  }
  const pts = dts.slice();
  const ctts = box('ctts');
  if (ctts) {
    const cttsVersion = view.getUint8(ctts.start);
    sample = 0;
    const n = view.getUint32(ctts.start + FULL);
    for (let r = 0; r < n; r++) {
      const repeat = view.getUint32(ctts.start + FULL + 4 + 8 * r);
      const shift = cttsVersion
        ? view.getInt32(ctts.start + FULL + 8 + 8 * r)
        : view.getUint32(ctts.start + FULL + 8 + 8 * r);
      for (let k = 0; k < repeat && sample < count; k++) pts[sample++] += shift;
    }
  }
  let first = Infinity;
  for (const t of pts) first = Math.min(first, t);
  for (let i = 0; i < count; i++) pts[i] -= first;

  const stss = box('stss');
  const keys: number[] = [];
  if (stss) {
    const n = view.getUint32(stss.start + FULL);
    for (let i = 0; i < n; i++) {
      keys.push(view.getUint32(stss.start + FULL + 4 + 4 * i) - 1);
    }
  } else {
    for (let i = 0; i < count; i++) keys.push(i);
  }
  return {
    codec,
    description,
    width,
    height,
    timescale,
    offsets,
    sizes,
    pts,
    dts,
    keys,
  };
}

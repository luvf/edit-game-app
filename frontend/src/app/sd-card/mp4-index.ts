/**
 * What an MP4 video says of itself, read in its index (`moov`) without
 * reading the frames: its duration, its camera's time, a GoPro's firmware.
 *
 * A GoPro writes `ftyp | mdat (the frames, ~4 GB) | moov (the index, ~0.5 MB)`:
 * the header of each top-level box is read (a few bytes), then the whole
 * index.
 */
export interface Mp4Info {
  /** In seconds; null if the index does not give it. */
  duration: number | null;
  /** The start of the take by the camera clock, written as UTC. */
  createdAt: Date | null;
  /** A GoPro's firmware, empty for another camera. */
  firmware: string;
}

/** The seconds between 1904 (the MP4 epoch) and 1970. */
const MP4_EPOCH = 2082844800;
/** An index larger than this is not that of a camera video. */
export const MAX_INDEX = 64 * 1024 * 1024;

export async function bytes(
  file: Blob,
  start: number,
  end: number,
): Promise<DataView> {
  return new DataView(await file.slice(start, end).arrayBuffer());
}

export function type(view: DataView, offset: number): string {
  return String.fromCharCode(
    view.getUint8(offset),
    view.getUint8(offset + 1),
    view.getUint8(offset + 2),
    view.getUint8(offset + 3),
  );
}

/** Finds the index: its start and size in the file, or null. */
export async function findIndex(file: Blob): Promise<[number, number] | null> {
  let offset = 0;
  while (offset + 8 <= file.size) {
    const head = await bytes(file, offset, offset + 16);
    let size = head.getUint32(0);
    let header = 8;
    if (size === 1 && head.byteLength >= 16) {
      size = Number(head.getBigUint64(8));
      header = 16;
    } else if (size === 0) {
      size = file.size - offset;
    }
    if (size < header) return null;
    if (type(head, 4) === 'moov') return [offset + header, size - header];
    offset += size;
  }
  return null;
}

/** The child boxes of a box, by type: start of the content and size. */
export function children(view: DataView, start: number, end: number) {
  const found: { type: string; start: number; size: number }[] = [];
  let offset = start;
  while (offset + 8 <= end) {
    let size = view.getUint32(offset);
    let header = 8;
    if (size === 1) {
      size = Number(view.getBigUint64(offset + 8));
      header = 16;
    } else if (size === 0) {
      size = end - offset;
    }
    if (size < header || offset + size > end) break;
    found.push({
      type: type(view, offset + 4),
      start: offset + header,
      size: size - header,
    });
    offset += size;
  }
  return found;
}

/** Reads a video's index; an unreadable file gives empty info. */
export async function readMp4Info(file: Blob): Promise<Mp4Info> {
  const empty: Mp4Info = { duration: null, createdAt: null, firmware: '' };
  const found = await findIndex(file);
  if (!found || found[1] > MAX_INDEX) return empty;
  const [start, size] = found;
  const moov = await bytes(file, start, start + size);
  const blocks = children(moov, 0, moov.byteLength);
  const info = { ...empty };

  const mvhd = blocks.find((block) => block.type === 'mvhd');
  if (mvhd) {
    const version = moov.getUint8(mvhd.start);
    const at = mvhd.start + 4;
    const created =
      version === 1 ? Number(moov.getBigUint64(at)) : moov.getUint32(at);
    const timescale = moov.getUint32(at + (version === 1 ? 16 : 8));
    const length =
      version === 1
        ? Number(moov.getBigUint64(at + 20))
        : moov.getUint32(at + 12);
    if (timescale) info.duration = length / timescale;
    if (created) info.createdAt = new Date((created - MP4_EPOCH) * 1000);
  }

  const udta = blocks.find((block) => block.type === 'udta');
  if (udta) {
    const firm = children(moov, udta.start, udta.start + udta.size).find(
      (block) => block.type === 'FIRM',
    );
    if (firm) {
      const raw = new Uint8Array(
        moov.buffer,
        moov.byteOffset + firm.start,
        firm.size,
      );
      info.firmware = new TextDecoder().decode(raw).replace(/\0+$/, '').trim();
    }
  }
  return info;
}

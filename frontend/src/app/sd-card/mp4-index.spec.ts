import { readMp4Info } from './mp4-index';

/** Un bloc MP4 : taille, type, contenu. */
function box(type: string, ...content: Uint8Array[]): Uint8Array {
  const size = 8 + content.reduce((n, c) => n + c.length, 0);
  const out = new Uint8Array(size);
  new DataView(out.buffer).setUint32(0, size);
  out.set(new TextEncoder().encode(type), 4);
  let offset = 8;
  for (const part of content) {
    out.set(part, offset);
    offset += part.length;
  }
  return out;
}

/** A version 0 `mvhd`: creation, timescale and duration. */
function mvhd(
  created: number,
  timescale: number,
  duration: number,
): Uint8Array {
  const body = new Uint8Array(100);
  const view = new DataView(body.buffer);
  view.setUint32(4, created);
  view.setUint32(12, timescale);
  view.setUint32(16, duration);
  return box('mvhd', body);
}

/** 2026-09-04T19:38:06Z en secondes depuis 1904. */
const CREATED = Date.UTC(2026, 8, 4, 19, 38, 6) / 1000 + 2082844800;

describe('readMp4Info', () => {
  it('reads a GoPro index placed after the pictures', async () => {
    const file = new Blob([
      box('ftyp', new Uint8Array(12)),
      box('mdat', new Uint8Array(5000)),
      box(
        'moov',
        mvhd(CREATED, 1000, 534_549),
        box('udta', box('FIRM', new TextEncoder().encode('H21.01.01.62.00'))),
      ),
    ]);

    const info = await readMp4Info(file);

    expect(info.duration).toBeCloseTo(534.549, 3);
    expect(info.createdAt?.toISOString()).toBe('2026-09-04T19:38:06.000Z');
    expect(info.firmware).toBe('H21.01.01.62.00');
  });

  it('gives nothing for a file without an index', async () => {
    const info = await readMp4Info(new Blob([box('ftyp', new Uint8Array(12))]));

    expect(info).toEqual({ duration: null, createdAt: null, firmware: '' });
  });
});

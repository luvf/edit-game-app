import {
  CardFile,
  dayNumber,
  goproName,
  groupTakes,
  isCameraVideo,
  suggestedOffset,
} from './card-plan';
import { lrvName } from './card-plan';

function cardFile(name: string, at: string | null, duration = 534.5): CardFile {
  return {
    file: new File([new Uint8Array(10)], name),
    info: { duration, createdAt: at ? new Date(at) : null, firmware: '' },
  };
}

describe('card plan', () => {
  it('reads GoPro names, old and new', () => {
    expect(goproName('GX021167.MP4')).toEqual({ take: 1167, chapter: '02' });
    expect(goproName('GOPR0123.MP4')).toEqual({ take: 123, chapter: '00' });
    expect(goproName('GP010123.MP4')).toEqual({ take: 123, chapter: '01' });
    expect(goproName('C0383.MP4')).toBeNull();
  });

  it('keeps only camera videos', () => {
    expect(isCameraVideo('GX011167.MP4')).toBeTrue();
    expect(isCameraVideo('C0383.mov')).toBeTrue();
    expect(isCameraVideo('GL011167.LRV')).toBeFalse();
    expect(isCameraVideo('._GX011167.MP4')).toBeFalse();
  });

  it('groups chapters into takes, in shooting order', () => {
    const takes = groupTakes([
      cardFile('GX021167.MP4', '2026-09-04T19:38:06Z'),
      cardFile('GX011168.MP4', '2026-09-04T21:00:00Z', 100),
      cardFile('GX011167.MP4', '2026-09-04T19:38:06Z'),
      cardFile('C0383.MP4', '2026-09-04T08:00:00Z', 60),
    ]);

    expect(takes.map((t) => t.take)).toEqual(['C0383', '1167', '1168']);
    expect(takes[1].files.map((f) => f.file.name)).toEqual([
      'GX011167.MP4',
      'GX021167.MP4',
    ]);
    expect(takes[1].duration).toBe(1069);
  });

  it('puts a take on its tournament day, from the corrected clock', () => {
    const at = new Date('2026-09-05T10:00:00Z');

    expect(dayNumber(at, 0, '2026-09-04')).toBe(2);
    expect(dayNumber(at, -86_400, '2026-09-04')).toBe(1);
    expect(dayNumber(at, 0, '2026-09-06')).toBe(0);
    expect(dayNumber(null, 0, '2026-09-04')).toBe(0);
  });

  it('suggests whole days when the clock is off', () => {
    const takes = groupTakes([
      cardFile('GX010815.MP4', '2021-07-09T23:59:19Z'),
    ]);

    const offset = suggestedOffset(takes, '2024-07-20');

    expect(offset).not.toBeNull();
    expect(dayNumber(takes[0].recordedAt, offset ?? 0, '2024-07-20')).toBe(1);
    expect(
      suggestedOffset(
        groupTakes([cardFile('GX010815.MP4', '2024-07-21T10:00:00Z')]),
        '2024-07-20',
      ),
    ).toBeNull();
  });
});

describe('lrvName', () => {
  it('names the low resolution copy a GoPro writes', () => {
    expect(lrvName('GX011167.MP4')).toBe('GL011167.LRV');
    expect(lrvName('GH020042.mp4')).toBe('GL020042.LRV');
    expect(lrvName('GOPR0123.MP4')).toBe('GOPR0123.LRV');
  });
});

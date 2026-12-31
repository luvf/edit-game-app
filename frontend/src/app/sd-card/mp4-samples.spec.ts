import { avcCodec, hevcCodec, VideoTrack } from './mp4-samples';
import { decodeRun, nearestKey, picks } from './take-sampler';

describe('mp4 samples', () => {
  it('names an HEVC track as WebCodecs wants it', () => {
    // A GoPro's Main profile, level 5.1, compatibility flags 0x60000000.
    const hvcC = new Uint8Array(23);
    hvcC.set([1, 0x01, 0x60, 0, 0, 0, 0xb0, 0, 0, 0, 0, 0, 153]);
    expect(hevcCodec('hvc1', hvcC)).toBe('hvc1.1.6.L153.B0');
  });

  it('names an H.264 track', () => {
    expect(avcCodec('avc1', new Uint8Array([1, 0x64, 0x00, 0x2a]))).toBe(
      'avc1.64002a',
    );
  });

  // 60 images a second, an image-cle a second, a little after the second.
  const track: VideoTrack = {
    codec: '',
    description: new Uint8Array(),
    width: 1920,
    height: 1080,
    timescale: 60000,
    offsets: [],
    sizes: [],
    pts: Array.from({ length: 7200 }, (_, i) => i * 1001),
    dts: Array.from({ length: 7200 }, (_, i) => i * 1001),
    keys: Array.from({ length: 120 }, (_, i) => i * 60),
  };

  it('reads the images the lane reads, from the nearest image-cle', () => {
    // 100 s: the images-cles are at 99.099 s and 100.1 s.
    expect(nearestKey(track, 100 * 60000)).toBe(6000);
    const run = decodeRun(track, 100, 0.1);
    expect(run[0]).toBe(6000);
    // Like ffmpeg in the lane: 2 images (1/30 s) after it, then 6 more.
    expect(run.length).toBe(9);
    expect(picks(track, run, 0.1)).toEqual([2, 8]);
  });
});

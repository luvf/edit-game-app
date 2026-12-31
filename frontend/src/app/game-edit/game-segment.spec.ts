import { msgIn } from '../core/i18n/i18n.testing';

const fr = msgIn('fr');
import { clock, segmentLabel } from './game-segment';

describe('game segment', () => {
  it('writes a length as a clock', () => {
    expect(clock(65)).toBe('1:05');
    expect(clock(3725)).toBe('1:02:05');
  });

  it('says nothing for a game of whole files', () => {
    expect(segmentLabel({ files: ['A.MP4'] })).toBeNull();
    expect(
      segmentLabel({ files: ['A.MP4'], source_start: 0, source_end: null }),
    ).toBeNull();
  });

  it('places a game in its rushes', () => {
    expect(
      fr(
        segmentLabel({
          files: ['GX011167.MP4', 'GX021167.MP4'],
          source_start: 530,
          source_end: 3,
        }),
      ),
    ).toBe('de 8:50 dans GX011167.MP4 à 0:03 dans GX021167.MP4');
    expect(
      fr(
        segmentLabel({ files: ['A.MP4'], source_start: 90, source_end: null }),
      ),
    ).toBe('de 1:30 dans A.MP4 à la fin de A.MP4');
  });
});

import { lastPointScored, suggestionForPoint } from './cut-detail';
import { CutSideGuess } from '../../core/models/models';

/** A model suggestion, as it arrives in `comment.sides`. */
function guess(
  inFrame: number,
  outFrame: number,
  point: 'left' | 'right',
): CutSideGuess {
  return { in: inFrame, out: outFrame, point, confidence: 0.9 };
}

describe('suggestionForPoint', () => {
  const sides = [guess(100, 200, 'left'), guess(400, 600, 'right')];

  it('returns the suggestion of the point it covers', () => {
    expect(suggestionForPoint(sides, { in: 400, out: 600 })?.point).toBe(
      'right',
    );
  });

  it('follows a point whose boundaries were moved', () => {
    // The editor lengthened the start and shortened the end: it is still the
    // same point, and the model's opinion must follow it.
    expect(suggestionForPoint(sides, { in: 380, out: 540 })?.point).toBe(
      'right',
    );
  });

  it('takes the suggestion that covers most', () => {
    expect(suggestionForPoint(sides, { in: 150, out: 450 })?.point).toBe(
      'left',
    );
  });

  it('says nothing on a point added elsewhere', () => {
    expect(suggestionForPoint(sides, { in: 800, out: 900 })).toBeNull();
  });

  it('says nothing when two points touch without overlapping', () => {
    expect(suggestionForPoint(sides, { in: 200, out: 400 })).toBeNull();
  });

  it('says nothing without suggestions', () => {
    expect(suggestionForPoint(undefined, { in: 100, out: 200 })).toBeNull();
  });
});

describe('lastPointScored', () => {
  const point = (at: number, side: 'left' | 'right' | 'nopoint') => ({
    in: at,
    out: at + 100,
    point: side,
  });

  it('is true once the latest point has a side, whatever the order', () => {
    expect(lastPointScored([point(500, 'left'), point(100, 'nopoint')])).toBe(
      true,
    );
    expect(lastPointScored([point(100, 'right'), point(500, 'nopoint')])).toBe(
      false,
    );
    expect(lastPointScored([])).toBe(false);
  });
});

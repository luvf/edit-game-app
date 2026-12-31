import { sampleTimes } from './take-sampler';

describe('sampleTimes', () => {
  it('samples every 5 s, chapters end to end', () => {
    expect(sampleTimes([12, 10])).toEqual([
      { row: 0, file: 0, at: 0 },
      { row: 1, file: 0, at: 5 },
      { row: 2, file: 0, at: 10 },
      { row: 3, file: 1, at: 3 },
      { row: 4, file: 1, at: 8 },
    ]);
  });

  it('reads a sample too close to its chapter end a little earlier', () => {
    expect(sampleTimes([10.1, 5])[2]).toEqual({
      row: 2,
      file: 0,
      at: jasmine.any(Number),
    });
    expect(sampleTimes([10.1, 5])[2].at).toBeCloseTo(9.9);
  });
});

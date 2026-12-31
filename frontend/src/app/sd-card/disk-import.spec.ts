import { DiskTake } from '../core/services/card.service';
import { diskDays } from './disk-import';

describe('diskDays', () => {
  const take = (recorded_at: string | null): DiskTake => ({
    take: '1',
    duration: 600,
    size: 1,
    recorded_at,
    files: [],
  });

  it('puts the takes on the days of the tournament', () => {
    expect(
      diskDays(
        [take('2026-09-26T09:00:00Z'), take('2026-09-27T10:00:00Z')],
        '2026-09-26',
      ),
    ).toEqual([1, 2]);
  });

  it('shifts a camera clock that is off, and dates nothing before day 1', () => {
    expect(
      diskDays([take('2016-01-01T09:00:00Z'), take(null)], '2026-09-26'),
    ).toEqual([1, 1]);
  });
});

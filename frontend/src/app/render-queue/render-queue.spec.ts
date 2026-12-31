import { msgIn, translateIn } from '../core/i18n/i18n.testing';

const t = translateIn('fr');
const fr = msgIn('fr');

import {
  formatDuration,
  jobSeconds,
  predictionText,
  predictTimeline,
  rowActions,
  STATUS_LABELS,
  STATUS_SEVERITY,
  toRow,
  queueOrder,
} from './render-queue';

describe('rowActions', () => {
  it('launches a job not launched yet, and relaunches a failed one', () => {
    expect(rowActions('CREATED').map((a) => [a.kind, t(a.label)])).toEqual([
      ['run', 'Lancer'],
    ]);
    expect(rowActions('FAILED').map((a) => [a.kind, t(a.label)])).toEqual([
      ['reset', 'Relancer'],
    ]);
  });

  it('takes a waiting job out of the queue, and stops a running one', () => {
    expect(rowActions('WAITING').map((a) => a.kind)).toEqual(['reset']);
    expect(rowActions('RUNNING').map((a) => t(a.label))).toEqual(['Arrêter']);
  });

  it('offers nothing on a finished job', () => {
    expect(rowActions('DONE')).toEqual([]);
  });
});

describe('STATUS_LABELS', () => {
  it('names every status of the server', () => {
    expect(Object.keys(STATUS_LABELS).sort()).toEqual([
      'CREATED',
      'DONE',
      'FAILED',
      'RUNNING',
      'WAITING',
    ]);
  });
});

describe('job duration', () => {
  const started = '2026-11-14T10:00:00Z';

  it('runs from the start to the end of a finished job', () => {
    const item = {
      started_at: started,
      finished_at: '2026-11-14T11:02:05Z',
      status: 'DONE',
    };
    expect(formatDuration(jobSeconds(item))).toBe('1:02:05');
  });

  it('runs until now for a job still running', () => {
    const item = { started_at: started, finished_at: null, status: 'RUNNING' };
    const now = new Date('2026-11-14T10:03:07Z').getTime();
    expect(formatDuration(jobSeconds(item, now))).toBe('3:07');
  });

  it('is empty for a job not started, or stopped without an end', () => {
    expect(
      jobSeconds({ started_at: null, finished_at: null, status: 'CREATED' }),
    ).toBeNull();
    expect(
      jobSeconds({ started_at: started, finished_at: null, status: 'FAILED' }),
    ).toBeNull();
    expect(formatDuration(null)).toBe('-');
  });
});

describe('toRow', () => {
  it('names the game, the cut and the status as the table shows them', () => {
    const row = toRow(
      {
        pk: 1,
        game_name: '1143',
        cut_name: 'mh vs bp',
        preset: 'youtube',
        metadata: 'youtube',
        status: 'RUNNING',
        started_at: '2026-11-15T15:31:27Z',
      },
      t,
    );
    expect([row.gameLabel, row.cutLabel, row.statusLabel]).toEqual([
      '1143',
      'mh vs bp',
      'En cours',
    ]);
    expect(row.startedTime).toBe(Date.parse('2026-11-15T15:31:27Z'));
    expect(row.finishedTime).toBe(0);
  });

  it('gives every status a colour', () => {
    expect(Object.keys(STATUS_SEVERITY).sort()).toEqual(
      Object.keys(STATUS_LABELS).sort(),
    );
  });
});

describe('queueOrder', () => {
  const job = (status: string, at: Partial<Record<string, string>> = {}) => ({
    pk: 0,
    preset: 'high',
    metadata: '',
    status,
    created_at: '2026-11-15T10:00:00Z',
    ...at,
  });

  it('puts the finished jobs, then the running one, then the waiting ones', () => {
    const order = [
      job('WAITING'),
      job('RUNNING', { started_at: '2026-11-15T12:00:00Z' }),
      job('CREATED'),
      job('DONE', { finished_at: '2026-11-15T11:00:00Z' }),
    ]
      .sort((a, b) => queueOrder(a) - queueOrder(b))
      .map((j) => j.status);
    expect(order).toEqual(['DONE', 'RUNNING', 'WAITING', 'CREATED']);
  });

  it('orders the pending jobs by priority, then by creation, whatever their status', () => {
    const order = [
      {
        ...job('WAITING', { created_at: '2026-11-15T09:00:00Z' }),
        priority: 3,
      },
      {
        ...job('CREATED', { created_at: '2026-11-15T11:00:00Z' }),
        priority: 1,
      },
      {
        ...job('CREATED', { created_at: '2026-11-15T08:00:00Z' }),
        priority: 3,
      },
      {
        ...job('FAILED', { finished_at: '2026-11-15T07:00:00Z' }),
        priority: 0,
      },
    ]
      .sort((a, b) => queueOrder(a) - queueOrder(b))
      .map((j) => `${j.status}:${j.priority}`);
    expect(order).toEqual(['CREATED:1', 'CREATED:3', 'WAITING:3', 'FAILED:0']);
  });

  it('lists the finished jobs oldest first, so the last one sits by the running one', () => {
    const early = job('DONE', { finished_at: '2026-11-15T09:00:00Z' });
    const late = job('DONE', { finished_at: '2026-11-15T11:00:00Z' });
    expect(queueOrder(early)).toBeLessThan(queueOrder(late));
  });
});

describe('predictTimeline', () => {
  const now = new Date('2026-11-23T12:00:00Z').getTime();
  const at = (minutes: number) =>
    new Date(now + minutes * 60_000).toISOString();
  const job = (pk: number, status: string, started_at?: string) =>
    ({ pk, status, started_at, preset: '', metadata: '' }) as never;
  const estimate = (seconds: number | null) => ({
    seconds,
    basis: 'history' as const,
    samples: 30,
    footage: null,
  });

  it('ends the running job at its start plus its predicted duration', () => {
    const predictions = predictTimeline(
      [job(1, 'RUNNING', at(-10))],
      { order: [1], jobs: { '1': estimate(1800) } },
      now,
    );

    expect(predictions.get(1)?.end).toBe(now + 20 * 60_000);
    expect(predictions.get(1)?.overdue).toBeFalse();
  });

  it('chains the waiting jobs after it, in the worker order', () => {
    const predictions = predictTimeline(
      [job(1, 'RUNNING', at(-10)), job(2, 'CREATED'), job(3, 'WAITING')],
      {
        order: [1, 3, 2],
        jobs: { '1': estimate(1800), '2': estimate(600), '3': estimate(300) },
      },
      now,
    );

    expect(predictions.get(3)?.start).toBe(now + 20 * 60_000);
    expect(predictions.get(2)?.start).toBe(now + 25 * 60_000);
    expect(predictions.get(2)?.end).toBe(now + 35 * 60_000);
  });

  it('pushes an overdue job to now, and the others after it', () => {
    const predictions = predictTimeline(
      [job(1, 'RUNNING', at(-60)), job(2, 'WAITING')],
      { order: [1, 2], jobs: { '1': estimate(1800), '2': estimate(600) } },
      now,
    );

    expect(predictions.get(1)?.overdue).toBeTrue();
    expect(predictions.get(1)?.end).toBe(now);
    expect(predictions.get(2)?.start).toBe(now);
    expect(fr(predictionText(predictions.get(1)!))).toContain('dépassée');
  });

  it('predicts nothing for a job without an estimate, nor a finished one', () => {
    const predictions = predictTimeline(
      [job(1, 'DONE', at(-60)), job(2, 'WAITING'), job(3, 'WAITING')],
      {
        order: [2, 3],
        jobs: { '1': estimate(60), '2': estimate(null), '3': estimate(60) },
      },
      now,
    );

    expect(predictions.has(1)).toBeFalse();
    expect(predictions.has(2)).toBeFalse();
    expect(predictions.get(3)?.start).toBe(now);
  });

  it('is empty before the forecast arrives', () => {
    expect(predictTimeline([job(1, 'WAITING')], null, now).size).toBe(0);
  });
});

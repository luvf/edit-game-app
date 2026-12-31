import { GameFilesService } from '../core/services/game-files.service';
import { UploadQueue } from './upload-queue';

describe('UploadQueue', () => {
  // A server that never answers: the files stay in the queue.
  const silent = {
    lookup: () => new Promise(() => undefined),
    quickFingerprint: () => new Promise(() => undefined),
  } as unknown as GameFilesService;

  it('never takes a file twice, under the same name on the server', () => {
    const queue = new UploadQueue(
      { tournamentUrl: '/t/1/', reuseOtherNames: false },
      silent,
    );
    const file = new File(['abcd'], 'GX011167.MP4');

    queue.add([file], () => 'carte_GX011167.MP4');
    queue.add([new File(['abcd'], 'GX011167.MP4')], () => 'carte_GX011167.MP4');

    expect(queue.rows().length).toBe(1);
    expect(queue.has('carte_GX011167.MP4')).toBeTrue();
    expect(queue.active()).toBeTrue();
    expect(queue.summary()).toEqual({
      finished: 0,
      total: 1,
      errors: 0,
      percent: 0,
    });
  });

  it('sends again a file left waiting for a confirmation', () => {
    const queue = new UploadQueue(
      { tournamentUrl: '/t/1/', reuseOtherNames: false },
      silent,
    );
    const file = new File(['abcd'], 'GX041136.MP4');
    queue.add([file], () => 'GX041136.MP4');
    queue.rows.update((rows) =>
      rows.map((row) => ({ ...row, state: 'duplicate' as const })),
    );

    queue.add([file], () => 'GX041136.MP4', true);

    expect(queue.rows().length).toBe(1);
    expect(queue.rows()[0].force).toBeTrue();
    expect(queue.rows()[0].state).not.toBe('duplicate');
  });
});

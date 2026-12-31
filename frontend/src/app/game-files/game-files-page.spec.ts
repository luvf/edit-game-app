import { msgIn, translateIn } from '../core/i18n/i18n.testing';

const t = translateIn('fr');
const fr = msgIn('fr');

import { Game } from '../core/models/models';
import { GameFile } from '../core/services/game-files.service';
import { cameraTime, diskState, gameSources, moved } from './game-files-page';
import { percent } from './rush-upload';

describe('game files page helpers', () => {
  it('moves a source up and down, never past the ends', () => {
    expect(moved(['a', 'b', 'c'], 1, -1)).toEqual(['b', 'a', 'c']);
    expect(moved(['a', 'b', 'c'], 1, 1)).toEqual(['a', 'c', 'b']);
    const list = ['a', 'b'];
    expect(moved(list, 0, -1)).toBe(list);
    expect(moved(list, 1, 1)).toBe(list);
  });

  it('reads the game files as a list', () => {
    expect(
      gameSources({ files: ['A.MP4', 'B.MP4'] } as unknown as Game),
    ).toEqual(['A.MP4', 'B.MP4']);
    expect(gameSources(null)).toEqual([]);
    expect(gameSources({ files: 'A.MP4' } as unknown as Game)).toEqual([]);
  });

  it('gives the share sent in whole percents', () => {
    expect(percent({ sent: 1, file: { size: 3 } })).toBe(33);
    expect(percent({ sent: 0, file: { size: 0 } })).toBe(0);
  });

  it('tells where a rush stands, from the disk or its upload', () => {
    const rush = (change: Partial<GameFile>) =>
      ({ on_disk: false, upload: '', ...change }) as GameFile;
    expect(t(diskState(rush({ on_disk: true })))).toBe('présent');
    expect(t(diskState(rush({ upload: 'transferring' })))).toBe(
      'copie vers le stockage…',
    );
    expect(t(diskState(rush({ upload: 'failed' })))).toBe('copie échouée');
    expect(t(diskState(rush({})))).toBe('absent');
  });

  it('shows the camera clock as it wrote it', () => {
    expect(cameraTime('2026-09-04T19:38:06+00:00')).toBe('2026-09-04 19:38');
    expect(cameraTime('')).toBe('—');
  });
});

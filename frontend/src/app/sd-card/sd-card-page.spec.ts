import { msgIn } from '../core/i18n/i18n.testing';

const fr = msgIn('fr');
import { Card, CardTake } from '../core/services/card.service';
import {
  analysisLabel,
  cameraClock,
  cardBusy,
  folderOf,
  previewLabel,
  renamed,
  resumeNames,
} from './sd-card-page';

function take(change: Partial<CardTake>): CardTake {
  return {
    pk: 1,
    take: '1167',
    files: [],
    recorded_at: null,
    duration: 0,
    size: 0,
    day_number: 1,
    field_number: null,
    order: 0,
    analysis: null,
    proposals: [],
    urls: [],
    durations: [],
    curve: [],
    lrv_urls: [],
    lrv_files: [],
    ...change,
  };
}

describe('sd card page helpers', () => {
  it('tells where a take analysis stands', () => {
    const analysis = {
      status: 'running' as const,
      done: 30,
      total: 120,
      device: 'cuda',
      missing: 0,
      error: '',
    };
    expect(fr(analysisLabel(take({})))).toBe('en attente de ses fichiers');
    expect(fr(analysisLabel(take({ analysis })))).toBe('analyse 25 % (cuda)');
    expect(
      fr(
        analysisLabel(
          take({
            analysis: { ...analysis, status: 'done' },
            proposals: [
              {
                pk: 1,
                start: 0,
                end: 600,
                confidence: 0.9,
                order: 0,
                game: null,
              },
            ],
          }),
        ),
      ),
    ).toBe('1 game(s) proposée(s)');
    expect(
      fr(
        analysisLabel(
          take({ analysis: { ...analysis, status: 'failed', error: 'x' } }),
        ),
      ),
    ).toBe('échec : x');
  });

  it('follows a card while files arrive or an analysis runs', () => {
    const card = {
      progress: {
        files: {},
        counts: {
          to_send: 0,
          partial: 0,
          copying: 0,
          échec: 0,
          in_place: 2,
        },
        total: 2,
      },
      takes: [take({})],
    } as unknown as Card;
    expect(cardBusy(card)).toBeFalse();
    card.takes[0].analysis = {
      status: 'waiting',
      done: 0,
      total: 0,
      device: '',
      missing: 0,
      error: '',
    };
    expect(cardBusy(card)).toBeTrue();
  });

  it('shows the camera clock as written', () => {
    expect(cameraClock(new Date('2026-09-04T19:38:06Z'))).toBe(
      '2026-09-04 19:38',
    );
    expect(cameraClock(null)).toBe('—');
  });

  it('names the folder as the server will', () => {
    expect(folderOf('  Terrain 3   Samedi Été ')).toBe('terrain_3_samedi_ete');
    // Without a name, no folder.
    expect(folderOf('  ')).toBe('');
  });

  it('tells where a preview stands', () => {
    const state = {
      id: 'x',
      phase: 'reading' as const,
      done: 30,
      total: 120,
      proposals: [],
      error: '',
    };
    expect(fr(previewLabel(state))).toBe('lecture des images 25 %');
    expect(
      fr(
        previewLabel({
          ...state,
          phase: 'done',
          proposals: [{ start: 0, end: 600, confidence: 0.9 }],
        }),
      ),
    ).toBe('1 game(s) proposée(s)');
    expect(previewLabel(undefined)).toBeNull();
  });

  it('renames a file after its card', () => {
    expect(renamed('terrain-3', 'GX011167.MP4')).toBe('terrain-3_GX011167.MP4');
  });

  it('finds on the PC the files of a card still to send', () => {
    const file = (name: string) => new File(['x'], name);
    const card = {
      folder: 'samedi',
      takes: [
        take({ files: ['samedi_GX011167.MP4', 'samedi_GX021167.MP4'] }),
        take({ files: ['samedi_GX011168.MP4'] }),
      ],
      progress: {
        files: {
          'samedi_GX011167.MP4': 'in_place',
          'samedi_GX011168.MP4': 'copying',
        },
        counts: {},
        total: 3,
      },
    } as unknown as Card;
    const second = file('GX021167.MP4');

    const { names, absent } = resumeNames(card, [
      file('GX011167.MP4'),
      second,
      file('GL021167.LRV'),
    ]);

    expect([...names.entries()]).toEqual([[second, 'samedi_GX021167.MP4']]);
    // GX011168 is on its way: already received, it does not go again.
    expect(absent).toBe(0);
  });

  it('sends the light copies of a card first, when the PC has them', () => {
    const file = (name: string) => new File(['x'], name);
    const card = {
      folder: 'samedi',
      takes: [
        take({
          files: ['samedi/GX011167.MP4', 'samedi/GX021167.MP4'],
          lrv_files: ['samedi/GL011167.LRV', 'samedi/GL021167.LRV'],
        }),
      ],
      progress: { files: {}, counts: {}, total: 2 },
    } as unknown as Card;
    const video = file('GX011167.MP4');
    const light = file('GL011167.LRV');

    const { names, absent } = resumeNames(card, [video, light]);

    // GL021167.LRV is not there: a missing copy is not missing.
    expect([...names.values()]).toEqual(['GL011167.LRV', 'GX011167.MP4']);
    expect(absent).toBe(1);
    expect([
      ...resumeNames(card, [video, light], false).names.values(),
    ]).toEqual(['GX011167.MP4']);
  });
});

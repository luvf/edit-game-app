import { decide } from './rush-upload';
import { RushLookup } from '../core/services/game-files.service';

const nothing: RushLookup = { name: 'C0001.MP4', same_name: null, matches: [] };

describe('decide', () => {
  it('sends when the server knows nothing, or cannot answer', () => {
    expect(decide(nothing)).toEqual({ action: 'upload' });
    expect(decide(null)).toEqual({ action: 'upload' });
  });

  it('reuses a rush of the same name and content', () => {
    const found: RushLookup = {
      ...nothing,
      same_name: { status: 'recorded', same_content: true },
    };
    expect(decide(found)).toEqual({
      action: 'reuse',
      name: 'C0001.MP4',
      note: { key: 'upload.reusedInFolder' },
    });
  });

  it('reuses a rush of the same name when its content is unknown', () => {
    const found: RushLookup = {
      ...nothing,
      same_name: { status: 'uploading', same_content: null },
    };
    expect(decide(found)).toEqual(
      jasmine.objectContaining({ action: 'reuse', name: 'C0001.MP4' }),
    );
  });

  it('refuses another file under a name already taken', () => {
    const found: RushLookup = {
      ...nothing,
      same_name: { status: 'recorded', same_content: false },
    };
    expect(decide(found).action).toBe('refuse');
  });

  it('reuses the same content under its name in this tournament', () => {
    const found: RushLookup = {
      ...nothing,
      matches: [
        {
          tournament_pk: 1,
          tournament: 'Ici',
          name: 'GX011167.MP4',
          same_tournament: true,
        },
      ],
    };
    expect(decide(found)).toEqual(
      jasmine.objectContaining({ action: 'reuse', name: 'GX011167.MP4' }),
    );
  });

  it('asks before sending what another tournament already holds', () => {
    const found: RushLookup = {
      ...nothing,
      matches: [
        {
          tournament_pk: 2,
          tournament: 'WCC 2026',
          name: 'GX011167.MP4',
          same_tournament: false,
        },
      ],
    };
    expect(decide(found)).toEqual({
      action: 'ask',
      note: {
        key: 'upload.presentIn',
        params: { where: 'WCC 2026 (GX011167.MP4)' },
      },
    });
  });

  it('never reuses another name for a card: it waits for its own names', () => {
    const found = {
      name: 'carte_GX011167.MP4',
      same_name: null,
      matches: [
        {
          tournament_pk: 1,
          tournament: 'T',
          name: 'autre_GX011167.MP4',
          same_tournament: true,
        },
      ],
    };
    expect(decide(found, false)).toEqual({ action: 'upload' });
    expect(decide(found).action).toBe('reuse');
  });

  it('resumes a file received half way instead of reusing it', () => {
    const found = {
      name: 'GX031139.MP4',
      same_name: { status: 'partial' as const, same_content: null },
      matches: [],
    };
    expect(decide(found)).toEqual({ action: 'upload' });
  });
});

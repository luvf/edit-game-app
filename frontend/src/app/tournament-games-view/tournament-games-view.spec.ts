import {
  splitDescription,
  keepByRender,
  RenderFilter,
} from './tournament-games-view';

describe('keepByRender', () => {
  const rendered = { source_quality: 'youtube' };
  const bare = { source_quality: null };

  it('keeps by default the miniatures with a high or YouTube render', () => {
    const filter: RenderFilter = 'rendered';
    expect(keepByRender(rendered, filter)).toBeTrue();
    expect(keepByRender(bare, filter)).toBeFalse();
  });

  it('shows the others on their own, or everything', () => {
    expect(keepByRender(bare, 'none')).toBeTrue();
    expect(keepByRender(rendered, 'none')).toBeFalse();
    expect(keepByRender(bare, 'all')).toBeTrue();
    expect(keepByRender(rendered, 'all')).toBeTrue();
  });
});

describe('describe', () => {
  it('splits a YouTube description into header, links and chapters', () => {
    const parts = splitDescription(
      "Mécan'hydre vs Pink Pain\nRefered by : Usv jena\n2026-09-26\n\n" +
        'https://tugeny.org/t\nhttps://turniere.jugger.org/t\n\n' +
        '00:00 Point 1\n00:16 Point 2\n1:02:03 Point 3',
    );
    expect(parts.lines).toEqual([
      "Mécan'hydre vs Pink Pain",
      'Refered by : Usv jena',
      '2026-09-26',
    ]);
    expect(parts.links.length).toBe(2);
    expect(parts.chapters).toEqual([
      { time: '00:00', label: 'Point 1' },
      { time: '00:16', label: 'Point 2' },
      { time: '1:02:03', label: 'Point 3' },
    ]);
  });

  it('is empty without a description', () => {
    expect(splitDescription(null)).toEqual({
      lines: [],
      links: [],
      chapters: [],
    });
  });
});

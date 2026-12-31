import { teamOptions } from './team-select';

describe('teamOptions', () => {
  it('offers each team by name, its link as the value, sorted', () => {
    const team = (name: string, href?: string) =>
      ({
        name,
        _links: href ? { self: { href } } : undefined,
      }) as never;
    expect(
      teamOptions([
        team('Schatten', '/teams/2/'),
        team("Mécan'hydre", '/teams/1/'),
        team('Sans lien'),
      ]),
    ).toEqual([
      { label: "Mécan'hydre", value: '/teams/1/' },
      { label: 'Schatten', value: '/teams/2/' },
    ]);
  });
});

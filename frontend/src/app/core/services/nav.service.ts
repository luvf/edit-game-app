import { Injectable, signal } from '@angular/core';

export type NavLink = {
  /** Text shown as is: a tournament name, for example. */
  label?: string;
  /** Translation key of the text, when it is not a name. */
  labelKey?: string;
  routerLink: string | string[];
  queryParams?: Record<string, unknown>;
};

export type NavAction = {
  /** Translation key of the button text. */
  labelKey: string;
  onClick: () => void;
  /** The hover text, read again at each display. */
  title?: () => string;
};

/** A game's tournament, for the bar's link: its name and its address. */
export function tournamentLink(game: {
  _links?: { tournament?: { href?: string } };
  _embedded?: Record<string, unknown>;
}): { label?: string; labelKey?: string; url: string } | null {
  const url = game._links?.tournament?.href;
  if (!url) return null;
  const tournament = game._embedded?.['tournament'] as
    | { name?: string }
    | undefined;
  return tournament?.name
    ? { label: tournament.name, url }
    : { labelKey: 'nav.tournament', url };
}

@Injectable({ providedIn: 'root' })
export class NavService {
  private readonly extraLinks = signal<NavLink[]>([]);
  private readonly actions = signal<NavAction[]>([]);
  /** What the page shows: a tournament, for example. */
  readonly title = signal<string | null>(null);
  /** The views of one object, as a switch: editing or thumbnails. */
  readonly views = signal<NavLink[]>([]);

  links() {
    return this.extraLinks();
  }

  actionLinks() {
    return this.actions();
  }

  setLinks(links: NavLink[]) {
    this.extraLinks.set(links);
  }

  setActions(actions: NavAction[]) {
    this.actions.set(actions);
  }

  /**
   * The title and views of a tournament, shared by its pages. `withAnalysis`:
   * the import pages also show the tab of their cards' analysis.
   */
  setTournament(
    name: string | null | undefined,
    tournamentUrl: string,
    withAnalysis = false,
  ) {
    this.extraLinks.set([]);
    this.title.set(name ?? null);
    this.views.set(tournamentViews(tournamentUrl, withAnalysis));
  }

  /**
   * The link to the tournament, the name and the views of a game, shared by
   * its editing and files pages.
   */
  setGame(
    name: string | null | undefined,
    gameUrl: string,
    tournament: { label?: string; labelKey?: string; url: string } | null,
  ) {
    this.extraLinks.set(
      tournament
        ? [
            {
              label: tournament.label,
              labelKey: tournament.labelKey,
              routerLink: ['/tournament/video-editing'],
              queryParams: { url: tournament.url },
            },
          ]
        : [],
    );
    this.title.set(name ?? null);
    this.views.set(gameViews(gameUrl));
  }

  clear() {
    this.extraLinks.set([]);
    this.actions.set([]);
    this.title.set(null);
    this.views.set([]);
  }
}

/**
 * The pages of a tournament: its editing, its thumbnails, the import of its
 * games (SD cards, rushes already on disk) and their analysis, to validate.
 */
export function tournamentViews(
  tournamentUrl: string,
  withAnalysis = false,
): NavLink[] {
  const views: NavLink[] = [
    {
      labelKey: 'nav.edit',
      routerLink: ['/tournament/video-editing'],
      queryParams: { url: tournamentUrl },
    },
    {
      labelKey: 'nav.thumbnails',
      routerLink: ['/tournament/games'],
      queryParams: { url: tournamentUrl },
    },
    {
      labelKey: 'nav.importGames',
      routerLink: ['/tournament/sd-card'],
      queryParams: { url: tournamentUrl },
    },
  ];
  if (withAnalysis) {
    views.push({
      labelKey: 'nav.analysis',
      routerLink: ['/tournament/sd-card/validate'],
      queryParams: { url: tournamentUrl },
    });
  }
  return views;
}

/** The two pages of a game: its editing and its files. */
export function gameViews(gameUrl: string): NavLink[] {
  return [
    {
      labelKey: 'nav.edit',
      routerLink: ['/game-edit'],
      queryParams: { url: gameUrl },
    },
    {
      labelKey: 'nav.files',
      routerLink: ['/game-files'],
      queryParams: { url: gameUrl },
    },
  ];
}

import { API_URL } from '../api-url';
import { Injectable } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import {
  Cut,
  CutCurves,
  DecodeSettings,
  Game,
  GameOverview,
  GameStorage,
  MlCutResponse,
  RedecodeResponse,
  RenderForecast,
  RenderQueueItem,
  Team,
  TmpImage,
  Video,
  Yt_Video,
} from '../models/models';
import { HateoasService } from '../hateoas.service';
import { map, Observable, throwError } from 'rxjs';

/**
 /**
 * Service providing HATEOAS-powered operations for Team resources.
 *
 * Features:
 * - Configures the collection endpoint for listing/creating teams.
 * - Inherits generic helpers to follow relations and invoke link-based actions.
 */
@Injectable({ providedIn: 'root' })
export class TeamService extends HateoasService<Team> {
  /**
   * Creates the service and sets the default collection URL for teams.
   *
   * Replace the URL as needed to match your backend configuration.
   *
   * @param http - Angular HttpClient instance injected by DI.
   * @param url - Optional URL override for the collection endpoint.
   */
  constructor(http: HttpClient) {
    super(http);
    this.setCollectionUrl(`${API_URL}teams/`);
  }
}

@Injectable({ providedIn: 'root' })
export class YTVideoService extends HateoasService<Yt_Video> {
  constructor(http: HttpClient) {
    super(http);
    this.setCollectionUrl(`${API_URL}yt_videos/`);
  }

  latest(limit: number = 20): Observable<Yt_Video[]> {
    return this.list().pipe(
      map((videos) =>
        videos
          .sort((a, b) => {
            const dateDiff =
              Date.parse(b.publication_date) - Date.parse(a.publication_date);
            return dateDiff || b.pk - a.pk;
          })
          .slice(0, limit),
      ),
    );
  }
}

@Injectable({ providedIn: 'root' })
export class TmpImageService extends HateoasService<TmpImage> {
  constructor(http: HttpClient) {
    super(http);
    this.setCollectionUrl(`${API_URL}tmp_images/`);
  }
}

@Injectable({ providedIn: 'root' })
export class CutsService extends HateoasService<Cut> {
  constructor(http: HttpClient) {
    super(http);
    this.setCollectionUrl(`${API_URL}cuts/`);
  }

  cut_types(): Observable<Array<{ code: string; label: string }>> {
    return this.http.get<Array<{ code: string; label: string }>>(
      `${this.baseUrl}cut-types/`,
    );
  }

  render_cut(resource: Cut, body: unknown = {}): Observable<RenderQueueItem> {
    return this.invoke_resource<RenderQueueItem>(resource, 'render', body);
  }

  rendered_video(resource: Cut, reload: boolean = false): Observable<Video> {
    return this.follow_resource<Video>(resource, 'rendered_video', reload);
  }

  gen_from_file(resource: Cut, uploadFile: File): Observable<Cut> {
    const link = resource._links?.gen_from_file;
    if (!link || !('href' in link)) {
      return throwError(
        () => new Error("Relation 'gen_from_xml' not found on the cut."),
      );
    }
    const formData = new FormData();
    formData.append('upload_file', uploadFile);
    return this.http.post(link.href, formData).pipe(
      map((resp) => {
        const parsed = this.parse(resp);
        const result = (parsed as any).original
          ? ((parsed as any).original() as Cut)
          : (resp as Cut);
        (result as any)._parsed = parsed;
        return result;
      }),
    );
  }

  gen_from_rendered(
    resource: Cut,
    body: { path?: string; filename?: string } = {},
  ): Observable<Cut> {
    return this.invoke_resource<Cut>(resource, 'gen_from_rendered', body);
  }

  /**
   * Probability curves of the cut, at the resolution asked.
   *
   * `points` is a display resolution, not a truncation: the server reduces
   * each bucket, by maximum for the boundaries and by mean for `inside`, so
   * a peak stays a peak.
   */
  /**
   * Derives the cut again from its curves with other thresholds.
   *
   * Without `apply`, nothing is written: it is a preview, and the hand
   * corrections already made on this cut stay intact.
   */
  redecode(
    resource: Cut,
    settings: Partial<DecodeSettings>,
    apply = false,
  ): Observable<RedecodeResponse> {
    return this.invoke_resource<RedecodeResponse>(resource, 'redecode', {
      ...settings,
      apply,
    });
  }

  curves(resource: Cut, points = 1500): Observable<CutCurves> {
    const link = resource._links?.curves;
    if (!link || !('href' in link)) {
      return throwError(
        () => new Error("Relation 'curves' not found on the cut."),
      );
    }
    return this.http.get<CutCurves>(link.href, { params: { points } });
  }
}

@Injectable({ providedIn: 'root' })
export class GamesService extends HateoasService<Game> {
  constructor(http: HttpClient) {
    super(http);
    this.setCollectionUrl(`${API_URL}games/`);
  }

  /** All the games, one row each, in a single request. */
  overview(): Observable<GameOverview[]> {
    return this.http.get<GameOverview[]>(`${this.baseUrl}overview/`);
  }

  /**
   * What each game keeps on disk, by pk. Slow on cold disks: to load after
   * the list. `tournamentPk` keeps to one tournament.
   */
  storage(tournamentPk?: number): Observable<Record<string, GameStorage>> {
    const query =
      tournamentPk === undefined ? '' : `?tournament=${tournamentPk}`;
    return this.http.get<Record<string, GameStorage>>(
      `${this.baseUrl}storage/${query}`,
    );
  }

  team1(resource: Game, reload: boolean = false): Observable<Team> {
    return this.follow_resource<Team>(resource, 'team1', reload);
  }

  team2(resource: Game, reload: boolean = false): Observable<Team> {
    return this.follow_resource<Team>(resource, 'team2', reload);
  }

  proxy_video(resource: Game, reload: boolean = false): Observable<Video> {
    return this.follow_resource<Video>(resource, 'video_proxy', reload);
  }

  /** Archive video of the game. The relation only exists if an archive is linked. */
  archive_video(resource: Game, reload: boolean = false): Observable<Video> {
    return this.follow_resource<Video>(resource, 'archive_video', reload);
  }

  generateProxy(resource: Game, body: unknown = {}) {
    return this.invoke_resource<Game>(resource, 'generate_proxy', body);
  }

  cuts(resource: Game, reload: boolean = false): Observable<Cut[]> {
    return this.follow_resource<Cut[]>(resource, 'cuts', reload);
  }

  create_cut(resource: Game, body: unknown = {}): Observable<Cut> {
    return this.invoke_resource<Cut>(resource, 'create_cut', body);
  }

  /** Deletes the YouTube masters of the game that are already uploaded. */
  clean_youtube_renders(
    resource: Game,
  ): Observable<{ deleted: number; freed: number; kept: number }> {
    return this.invoke_resource<{
      deleted: number;
      freed: number;
      kept: number;
    }>(resource, 'clean_youtube_renders', {});
  }

  create_archive(resource: Game, body: unknown = {}): Observable<Game> {
    return this.invoke_resource<Game>(resource, 'create_archive', body);
  }

  /**
   * Creates an empty cut and queues the model to fill it.
   *
   * The cut comes back at once, empty: there is a tab to open while the
   * queue works, and `render_queue_item_id` says where the job stands.
   */
  ml_cut(
    resource: Game,
    body: { name?: string; run?: string } = {},
  ): Observable<MlCutResponse> {
    return this.invoke_resource<MlCutResponse>(resource, 'ml_cut', body);
  }
}

@Injectable({ providedIn: 'root' })
export class RenderQueueService extends HateoasService<RenderQueueItem> {
  constructor(http: HttpClient) {
    super(http);
    this.setCollectionUrl(`${API_URL}render-queue/`);
  }

  run(item: RenderQueueItem): Observable<RenderQueueItem> {
    return this.invoke_resource<RenderQueueItem>(item, 'run');
  }

  reset(item: RenderQueueItem): Observable<RenderQueueItem> {
    return this.invoke_resource<RenderQueueItem>(item, 'reset');
  }

  /** The number of jobs of each status, for the navigation badge. */
  counts(): Observable<Record<string, number>> {
    return this.http.get<Record<string, number>>(
      `${API_URL}render-queue/counts/`,
    );
  }

  /** The expected duration of each unfinished job, in the worker's order. */
  forecast(): Observable<RenderForecast> {
    return this.http.get<RenderForecast>(`${API_URL}render-queue/forecast/`);
  }
}

@Injectable({ providedIn: 'root' })
export class VideoService extends HateoasService<Video> {
  constructor(http: HttpClient) {
    super(http);
    this.setCollectionUrl(`${API_URL}videos/`);
  }

  game(resource: Video, reload: boolean = false): Observable<Game> {
    return this.follow_resource<Game>(resource, 'game', reload);
  }
  cut(resource: Video, reload: boolean = false): Observable<Cut> {
    return this.follow_resource<Cut>(resource, 'cut', reload);
  }
}

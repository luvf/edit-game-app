import { API_URL } from '../api-url';
import { inject, Injectable } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable } from 'rxjs';
import { Game } from '../models/models';

/** What is sent of a take: its files by their name on the card. */
export interface CardTakeBody {
  take: string;
  files: string[];
  recorded_at: string | null;
  duration: number;
  /** The duration of each chapter, read in its index when sending. */
  file_durations?: number[];
  size: number;
  day_number: number;
  field_number: number | null;
  /** The preview the take gets its games from, when there is one. */
  preview?: string | null;
}

/** The games guessed from a take's frames, before anything is created. */
export interface SplitPreview {
  id: string;
  samples: number;
  status: 'receiving' | 'waiting' | 'running' | 'done' | 'failed';
  done: number;
  device: string;
  missing: number;
  probabilities: number[];
  proposals: { start: number; end: number; confidence: number }[];
  error: string;
}

/** Where the analysis lane is with a take. */
export interface TakeAnalysis {
  status: 'waiting' | 'running' | 'done' | 'failed';
  done: number;
  total: number;
  device: string;
  missing: number;
  error: string;
}

/** A game the model sees in a take, in seconds on the take. */
export interface GameProposal {
  pk: number;
  start: number;
  end: number;
  confidence: number;
  order: number;
  /** The game created from this proposal. */
  game: number | null;
}

/** A take as the server keeps it: its files in the card's folder. */
export interface CardTake extends CardTakeBody {
  pk: number;
  order: number;
  analysis: TakeAnalysis | null;
  proposals: GameProposal[];
  /** Where the player reads each chapter. */
  urls: string[];
  /** La duree de chaque chapitre, telle qu'enregistree. */
  durations: (number | null)[];
  /** The probability of play every 5 s, once the take is analysed. */
  curve: number[];
  /** The light copy (`.LRV`) of each chapter on the server, or null. */
  lrv_urls: (string | null)[];
  /** The server name of each chapter's light copy; empty: none. */
  lrv_files: string[];
}

/**
 * Where a file of a card stands, as a code the page translates. `partial`:
 * its upload stopped half way (page left), sending it again goes on from
 * there. `copying`: received whole, being copied.
 */
export type CardFileState =
  | 'to_send'
  | 'partial'
  | 'copying'
  | 'failed'
  | 'in_place';

/** Where the files of a card stand. */
export interface CardProgress {
  files: Record<string, CardFileState>;
  counts: Record<CardFileState, number>;
  total: number;
}

/** A card unloaded into a tournament. */
export interface Card {
  pk: number;
  tournament: number;
  name: string;
  folder: string;
  field_number: number;
  fields_per_take: boolean;
  clock_offset: number;
  /** Its files are renamed `<folder>_<name>`, without a sub-folder. */
  renamed: boolean;
  /** `disk`: its files were already in the folder, imported as they are. */
  source: 'card' | 'disk';
  /** The proxy of its games once their rushes are in place; empty: none. */
  proxy_preset: '' | 'low_lrv' | 'low' | 'medium' | 'high';
  created_at: string;
  takes: CardTake[];
  progress: CardProgress;
}

/** Ask for a take's games from its frames, without creating anything. */
@Injectable({ providedIn: 'root' })
export class SplitPreviewService {
  private http = inject(HttpClient);
  private baseUrl = `${API_URL}split-previews/`;

  open(samples: number): Observable<SplitPreview> {
    return this.http.post<SplitPreview>(this.baseUrl, { samples });
  }

  /** Sends the frames of a few instants: two per instant, in order. */
  frames(id: string, rows: number[], frames: Blob[]): Observable<unknown> {
    const body = new FormData();
    body.append('rows', JSON.stringify(rows));
    frames.forEach((frame, i) =>
      body.append('frames', frame, `${rows[i >> 1]}${i % 2 ? 'b' : 'a'}.jpg`),
    );
    return this.http.post(`${this.baseUrl}${id}/frames/`, body);
  }

  /**
   * Sends raw runs: for each instant, its frames as in the file, and which
   * to read; the server decodes them.
   */
  runs(
    id: string,
    codec: string,
    config: string,
    rows: number[],
    runs: { sizes: number[]; a: number; b: number; data: Blob }[],
  ): Observable<unknown> {
    const body = new FormData();
    body.append(
      'meta',
      JSON.stringify({
        codec,
        config,
        samples: runs.map((run, i) => ({
          row: rows[i],
          sizes: run.sizes,
          a: run.a,
          b: run.b,
        })),
      }),
    );
    body.append('data', new Blob(runs.map((run) => run.data)), 'runs.bin');
    return this.http.post(`${this.baseUrl}${id}/runs/`, body);
  }

  finish(id: string): Observable<SplitPreview> {
    return this.http.post<SplitPreview>(`${this.baseUrl}${id}/finish/`, {});
  }

  get(id: string): Observable<SplitPreview> {
    return this.http.get<SplitPreview>(`${this.baseUrl}${id}/`);
  }

  /** Gives the preview to a take already sent: its games come from it. */
  attach(id: string, take: number): Observable<SplitPreview> {
    return this.http.post<SplitPreview>(`${this.baseUrl}${id}/attach/`, {
      take,
    });
  }
}

/** A take found in the rush folder, that no card has. */
export interface DiskTake {
  take: string;
  duration: number;
  size: number;
  recorded_at: string | null;
  files: {
    name: string;
    size: number;
    duration: number | null;
    /** The games already reading this file. */
    games: string[];
    error: string;
  }[];
}

/** The SD cards unloaded into a tournament. */
@Injectable({ providedIn: 'root' })
export class CardService {
  private http = inject(HttpClient);
  private baseUrl = `${API_URL}cards/`;

  list(tournamentPk: number): Observable<Card[]> {
    return this.http.get<Card[]>(`${this.baseUrl}?tournament=${tournamentPk}`);
  }

  get(pk: number): Observable<Card> {
    return this.http.get<Card>(`${this.baseUrl}${pk}/`);
  }

  /** Creates the validated games; the server queues their proxy and archive. */
  createGames(card: Card, games: unknown[]): Observable<Game[]> {
    return this.http.post<Game[]>(`${this.baseUrl}${card.pk}/create-games/`, {
      games,
    });
  }

  /** The takes of the rush folder no card has; reads the unknown files. */
  disk(tournamentPk: number): Observable<DiskTake[]> {
    return this.http.get<DiskTake[]>(
      `${this.baseUrl}disk/?tournament=${tournamentPk}`,
    );
  }

  /** Makes a card of takes already in the folder: they get analysed. */
  importDisk(body: {
    tournament: number;
    name: string;
    field_number: number;
    takes: { files: string[]; day_number: number; field_number: number }[];
  }): Observable<Card> {
    return this.http.post<Card>(`${this.baseUrl}disk-import/`, body);
  }

  /** Changes a setting of the card (its proxy...); its takes stay. */
  update(card: Card, change: Partial<Card>): Observable<Card> {
    return this.http.patch<Card>(`${this.baseUrl}${card.pk}/`, change);
  }

  /** Forgets a card, its takes and its proposals; its files stay. */
  delete(card: Card): Observable<unknown> {
    return this.http.delete(`${this.baseUrl}${card.pk}/`);
  }

  /** Runs the analysis of the card's complete takes again. */
  /**
   * Runs the analysis again for the takes whose files are on the server;
   * `without_files`: those that are not, to read again from the PC.
   */
  analyse(card: Card): Observable<{ queued: number; without_files: number[] }> {
    return this.http.post<{ queued: number; without_files: number[] }>(
      `${this.baseUrl}${card.pk}/analyse/`,
      {},
    );
  }

  /** Records a card and its takes; the server returns each file's name. */
  create(body: {
    tournament: number;
    name: string;
    field_number: number;
    fields_per_take: boolean;
    clock_offset: number;
    renamed: boolean;
    takes: CardTakeBody[];
  }): Observable<Card> {
    return this.http.post<Card>(this.baseUrl, body);
  }
}

import { I18nService } from '../i18n/i18n.service';
import { inject, Injectable } from '@angular/core';
import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { firstValueFrom, Observable } from 'rxjs';

/** The kinds of files of a game. */
export type GameFileKind = 'rush' | 'archive' | 'proxy' | 'render';

/** Un fichier d'un match, tel que le serveur l'a enregistre. */
export interface GameFile {
  kind: GameFileKind;
  /** The name for a rush, the VideoFile pk for the others. */
  id: string;
  name: string;
  path: string;
  /** In bytes; null when it was never seen. */
  size: number | null;
  on_disk: boolean;
  url: string;
  quality: string;
  /** The cut of a render. */
  cut: string;
  /** Why it cannot be deleted now; empty otherwise. */
  blocked: string;
  /** What deleting it costs, shown in the confirmation. */
  warning: string;
  /** A rush on its way from an upload: its state, and why it failed. */
  upload?: '' | 'receiving' | 'received' | 'transferring' | 'failed';
  upload_error?: string;
  /** What was read in a rush: its duration, the start of the take. */
  duration?: number | null;
  recorded_at?: string;
}

/** The quick fingerprint of a file: its size, its first and last MB. */
export interface QuickFingerprint {
  size: number;
  head: string;
  tail: string;
}

/** An already known rush with the same fingerprint. */
export interface RushMatch {
  tournament_pk: number;
  tournament: string;
  name: string;
  same_tournament: boolean;
}

/** What the database knows of a file before it is sent. */
export interface RushLookup {
  name: string;
  /** A rush of this name in the tournament, and whether it has the same content (null: unknown). */
  same_name: {
    status: 'recorded' | 'uploading' | 'partial';
    same_content: boolean | null;
  } | null;
  matches: RushMatch[];
}

/** La part de chaque bout d'un fichier que l'empreinte rapide lit. */
export const EDGE_SIZE = 1024 * 1024;

/** The files of a game, by kind. */
export interface GameFiles {
  rushes: GameFile[];
  archive: GameFile[];
  proxy: GameFile[];
  renders: GameFile[];
  /** A render of the game is queued or running. */
  pending_job: boolean;
}

/** Where the upload of a file stands. */
export interface UploadProgress {
  name: string;
  sent: number;
  total: number;
}

/** The size of a chunk sent: big enough to go fast, small enough to resume. */
export const CHUNK_SIZE = 32 * 1024 * 1024;

/** How many times a chunk damaged on the way is sent again. */
const CHUNK_RETRIES = 3;

/**
 * The SHA-256 of a chunk, in hexadecimal; null when the browser does not
 * compute it (page served over http outside localhost).
 */
export async function sha256(blob: Blob): Promise<string | null> {
  const subtle = globalThis.crypto?.subtle;
  if (!subtle) return null;
  const digest = await subtle.digest('SHA-256', await blob.arrayBuffer());
  return Array.from(new Uint8Array(digest))
    .map((byte) => byte.toString(16).padStart(2, '0'))
    .join('');
}

/** What the server says of an upload before it resumes. */
interface UploadStatus {
  name: string;
  received: number;
  exists: boolean;
  /** The fingerprint of the last `part_tail_size` bytes of the partial file. */
  part_tail_sha256?: string | null;
  part_tail_size?: number;
}

/** The address of a resource's action, from its `self` link. */
export function actionUrl(selfHref: string, action: string): string {
  const base = selfHref.endsWith('/') ? selfHref : `${selfHref}/`;
  return `${base}${action}/`;
}

/** The server's error message, or else the request's. */
export function errorDetail(error: unknown): string {
  if (error instanceof HttpErrorResponse) {
    const body = error.error as Record<string, unknown> | null;
    if (typeof body?.['detail'] === 'string') return body['detail'];
    if (body && typeof body === 'object') {
      const fields = Object.entries(body).map(
        ([field, value]) =>
          `${field} : ${Array.isArray(value) ? value.join(' ') : String(value)}`,
      );
      if (fields.length) return fields.join(' · ');
    }
    return error.message;
  }
  return error instanceof Error ? error.message : String(error);
}

/**
 * The files of a game: list them, delete them, change its sources, and send
 * rushes into its tournament's folder.
 */
@Injectable({ providedIn: 'root' })
export class GameFilesService {
  private http = inject(HttpClient);
  private i18n = inject(I18nService);

  list(gameUrl: string): Observable<GameFiles> {
    return this.http.get<GameFiles>(actionUrl(gameUrl, 'files'));
  }

  /** Deletes a file; returns the updated list. Each kind has its action. */
  delete(gameUrl: string, file: GameFile): Observable<GameFiles> {
    return this.http.post<GameFiles>(
      actionUrl(gameUrl, `delete-${file.kind}`),
      {
        id: file.id,
      },
    );
  }

  setSources(
    gameUrl: string,
    files: string[],
  ): Observable<{ files: string[] }> {
    return this.http.post<{ files: string[] }>(
      actionUrl(gameUrl, 'set-sources'),
      { files },
    );
  }

  /**
   * Sends a file into the tournament's rushs folder, chunk by chunk.
   * Resumes where the server stopped: a cut upload restarts with the same
   * file. `progress` is called after each chunk.
   *
   * Each chunk goes with its SHA-256: the server checks it before writing,
   * and a chunk damaged on the way is sent again. Before resuming, the end
   * of the server's partial file is compared with that of the local file: if
   * it is not the same, the upload starts from zero.
   *
   * A rush of the same name already in the folder is not sent again: in a
   * tournament, a same name is the same file. `existed` says so. `duration`
   * is the duration the server read in the file received, if it gives it.
   * `target` is its name in the rushs folder, `card/GX011167.MP4` for a
   * card unloaded whole; by default, the file's name.
   */
  async uploadRush(
    tournamentUrl: string,
    file: File,
    progress: (state: UploadProgress) => void,
    cancelled: () => boolean = () => false,
    target: string = file.name,
  ): Promise<{ name: string; existed: boolean; duration?: number | null }> {
    if (file.size === 0)
      throw new Error(this.i18n.t('upload.emptyFile', { name: file.name }));
    const url = actionUrl(tournamentUrl, 'upload-rush');
    const name = encodeURIComponent(target);
    const status = await firstValueFrom(
      this.http.get<UploadStatus>(`${url}?name=${name}`),
    );
    if (status.exists) {
      progress({ name: file.name, sent: file.size, total: file.size });
      return { name: status.name, existed: true };
    }
    let offset = await this.resumeFrom(url, file, status, target);
    let duration: number | null | undefined;
    let retries = 0;
    progress({ name: file.name, sent: offset, total: file.size });
    while (offset < file.size) {
      if (cancelled()) throw new Error(this.i18n.t('upload.cancelled'));
      const chunk = file.slice(offset, offset + CHUNK_SIZE);
      const checksum = await sha256(chunk);
      try {
        const answer = await firstValueFrom(
          this.http.post<{
            received: number;
            done: boolean;
            duration?: number | null;
          }>(`${url}?name=${name}&offset=${offset}&total=${file.size}`, chunk, {
            headers: {
              'Content-Type': 'application/octet-stream',
              ...(checksum ? { 'X-Chunk-Sha256': checksum } : {}),
            },
          }),
        );
        offset = answer.received;
        retries = 0;
        if (answer.done) {
          duration = answer.duration;
          break;
        }
      } catch (error) {
        const http = error as HttpErrorResponse;
        // The server does not have what we thought: start from what it has.
        const received = http.error?.received;
        if (http.status === 409 && received != null) {
          offset = received;
          continue;
        }
        // The chunk arrived damaged: send it again, a few times.
        if (http.status === 422 && retries < CHUNK_RETRIES) {
          retries += 1;
          continue;
        }
        throw new Error(errorDetail(error));
      }
      progress({ name: file.name, sent: offset, total: file.size });
    }
    progress({ name: file.name, sent: file.size, total: file.size });
    return { name: status.name, existed: false, duration };
  }

  /**
   * Where to resume: where the server is, if the end of its partial file is
   * indeed that of the local file; otherwise from zero, after throwing away
   * what it had (another file of the same name).
   */
  private async resumeFrom(
    url: string,
    file: File,
    status: UploadStatus,
    target: string,
  ): Promise<number> {
    const received = status.received;
    if (!received) return 0;
    const tailSize = status.part_tail_size ?? 0;
    if (!status.part_tail_sha256 || !tailSize) return received;
    if (received > file.size) {
      await firstValueFrom(this.cancelUpload(url, target, false));
      return 0;
    }
    const local = await sha256(file.slice(received - tailSize, received));
    if (local === null || local === status.part_tail_sha256) return received;
    await firstValueFrom(this.cancelUpload(url, target, false));
    return 0;
  }

  /**
   * The quick fingerprint of a local file: 2 MB read on the user's disk,
   * nothing on the server. Null without fingerprint computing.
   */
  async quickFingerprint(file: File): Promise<QuickFingerprint | null> {
    const head = await sha256(file.slice(0, EDGE_SIZE));
    const tail = await sha256(
      file.slice(Math.max(file.size - EDGE_SIZE, 0), file.size),
    );
    if (head === null || tail === null) return null;
    return { size: file.size, head, tail };
  }

  /**
   * What the database already knows of a file: a rush of the same name, or
   * of the same content, here or in another tournament. Null when the server
   * cannot answer yet.
   */
  async lookup(
    tournamentUrl: string,
    name: string,
    fingerprint: QuickFingerprint | null,
  ): Promise<RushLookup | null> {
    const params = new URLSearchParams({ name });
    if (fingerprint) {
      params.set('size', String(fingerprint.size));
      params.set('head', fingerprint.head);
      params.set('tail', fingerprint.tail);
    }
    try {
      return await firstValueFrom(
        this.http.get<RushLookup>(
          `${actionUrl(tournamentUrl, 'rush-lookup')}?${params}`,
        ),
      );
    } catch (error) {
      if ((error as HttpErrorResponse).status === 404) return null;
      throw new Error(errorDetail(error));
    }
  }

  /** Restarts the copy of a received upload into the tournament's folder. */
  retryTransfer(tournamentUrl: string, name: string): Observable<unknown> {
    return this.http.post(
      `${actionUrl(tournamentUrl, 'upload-retry')}?name=${encodeURIComponent(name)}`,
      {},
    );
  }

  /** Gives up an upload: the server throws away what it had of it. */
  cancelUpload(
    url: string,
    filename: string,
    isTournament = true,
  ): Observable<unknown> {
    const action = isTournament ? actionUrl(url, 'upload-rush') : url;
    return this.http.delete(`${action}?name=${encodeURIComponent(filename)}`);
  }
}

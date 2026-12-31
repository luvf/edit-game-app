import { provideI18nTesting } from '../i18n/i18n.testing';
import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import {
  HttpTestingController,
  provideHttpClientTesting,
  TestRequest,
} from '@angular/common/http/testing';
import { provideZonelessChangeDetection } from '@angular/core';
import {
  actionUrl,
  CHUNK_SIZE,
  GameFilesService,
  sha256,
  UploadProgress,
} from './game-files.service';

const TOURNAMENT = 'http://localhost:8000/api/tournaments/3/';
const UPLOAD = `${TOURNAMENT}upload-rush/`;

/** Lets the service's promises move on to its next request. */
const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

describe('GameFilesService', () => {
  let service: GameFilesService;
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        provideI18nTesting(),
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
      ],
    });
    service = TestBed.inject(GameFilesService);
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  /** Waits for the service to send the `url` request: it hashes before sending. */
  async function next(url: string): Promise<TestRequest> {
    for (let tries = 0; tries < 300; tries++) {
      const found = http.match(url);
      if (found.length) return found[0];
      await sleep(10);
    }
    return http.expectOne(url);
  }

  it('builds action urls with or without a trailing slash', () => {
    expect(actionUrl('http://x/api/games/1', 'files')).toBe(
      'http://x/api/games/1/files/',
    );
    expect(actionUrl('http://x/api/games/1/', 'files')).toBe(
      'http://x/api/games/1/files/',
    );
  });

  it('asks the server where to resume, then sends the rest in chunks', async () => {
    const file = new File([new Uint8Array(CHUNK_SIZE + 10)], 'GX010001.MP4');
    const seen: UploadProgress[] = [];
    const done = service.uploadRush(TOURNAMENT, file, (p) => seen.push(p));

    http
      .expectOne(`${UPLOAD}?name=GX010001.MP4`)
      .flush({ name: 'GX010001.MP4', received: 4, exists: false });
    const first = await next(
      `${UPLOAD}?name=GX010001.MP4&offset=4&total=${file.size}`,
    );
    expect((first.request.body as Blob).size).toBe(CHUNK_SIZE);
    first.flush({ received: CHUNK_SIZE + 4, done: false });
    const last = await next(
      `${UPLOAD}?name=GX010001.MP4&offset=${CHUNK_SIZE + 4}&total=${file.size}`,
    );
    expect((last.request.body as Blob).size).toBe(6);
    last.flush({ received: file.size, done: true });

    expect(await done).toEqual({
      name: 'GX010001.MP4',
      existed: false,
      duration: undefined,
    });
    expect(seen.at(-1)).toEqual({
      name: 'GX010001.MP4',
      sent: file.size,
      total: file.size,
    });
  });

  it('resumes from what the server says it holds after a 409', async () => {
    const file = new File([new Uint8Array(10)], 'C0001.MP4');
    const done = service.uploadRush(TOURNAMENT, file, () => {});

    http
      .expectOne(`${UPLOAD}?name=C0001.MP4`)
      .flush({ name: 'C0001.MP4', received: 0, exists: false });
    (await next(`${UPLOAD}?name=C0001.MP4&offset=0&total=10`)).flush(
      { received: 7 },
      { status: 409, statusText: 'Conflict' },
    );
    const resumed = await next(`${UPLOAD}?name=C0001.MP4&offset=7&total=10`);
    expect((resumed.request.body as Blob).size).toBe(3);
    resumed.flush({ received: 10, done: true });

    expect(await done).toEqual({
      name: 'C0001.MP4',
      existed: false,
      duration: undefined,
    });
  });

  it('reuses a rush already in the folder without sending it', async () => {
    const file = new File([new Uint8Array(3)], 'C0001.MP4');
    const done = service.uploadRush(TOURNAMENT, file, () => {});

    http
      .expectOne(`${UPLOAD}?name=C0001.MP4`)
      .flush({ name: 'C0001.MP4', received: 0, exists: true });

    expect(await done).toEqual({ name: 'C0001.MP4', existed: true });
  });

  it('sends each chunk with its SHA-256 and resends a damaged one', async () => {
    const file = new File([new Uint8Array([1, 2, 3])], 'C0003.MP4');
    const done = service.uploadRush(TOURNAMENT, file, () => {});
    const expected = await sha256(new Blob([new Uint8Array([1, 2, 3])]));

    http
      .expectOne(`${UPLOAD}?name=C0003.MP4`)
      .flush({ name: 'C0003.MP4', received: 0, exists: false });
    const first = await next(`${UPLOAD}?name=C0003.MP4&offset=0&total=3`);
    expect(first.request.headers.get('X-Chunk-Sha256')).toBe(expected);
    first.flush(
      { detail: 'abîmé' },
      { status: 422, statusText: 'Unprocessable' },
    );
    (await next(`${UPLOAD}?name=C0003.MP4&offset=0&total=3`)).flush({
      received: 3,
      done: true,
      duration: 12.5,
    });

    expect(await done).toEqual({
      name: 'C0003.MP4',
      existed: false,
      duration: 12.5,
    });
  });

  it('restarts from zero when the partial file is another one', async () => {
    const file = new File([new Uint8Array([1, 2, 3, 4])], 'C0004.MP4');
    const done = service.uploadRush(TOURNAMENT, file, () => {});

    http.expectOne(`${UPLOAD}?name=C0004.MP4`).flush({
      name: 'C0004.MP4',
      received: 2,
      exists: false,
      part_tail_sha256: 'not-the-same',
      part_tail_size: 2,
    });
    const dropped = await next(`${UPLOAD}?name=C0004.MP4`);
    expect(dropped.request.method).toBe('DELETE');
    dropped.flush(null);
    (await next(`${UPLOAD}?name=C0004.MP4&offset=0&total=4`)).flush({
      received: 4,
      done: true,
    });

    expect((await done).name).toBe('C0004.MP4');
  });

  it('sends a file under its name in a card folder', async () => {
    const file = new File([new Uint8Array(3)], 'GX010042.MP4');
    const done = service.uploadRush(
      TOURNAMENT,
      file,
      () => {},
      () => false,
      'samedi-t3/GX010042.MP4',
    );
    const named = encodeURIComponent('samedi-t3/GX010042.MP4');

    http
      .expectOne(`${UPLOAD}?name=${named}`)
      .flush({ name: 'samedi-t3/GX010042.MP4', received: 0, exists: false });
    (await next(`${UPLOAD}?name=${named}&offset=0&total=3`)).flush({
      received: 3,
      done: true,
    });

    expect((await done).name).toBe('samedi-t3/GX010042.MP4');
  });

  it('deletes through the action of the file kind', () => {
    service
      .delete('http://x/api/games/1/', {
        kind: 'archive',
        id: '12',
      } as never)
      .subscribe();

    const request = http.expectOne('http://x/api/games/1/delete-archive/');
    expect(request.request.body).toEqual({ id: '12' });
    request.flush({});
  });
});

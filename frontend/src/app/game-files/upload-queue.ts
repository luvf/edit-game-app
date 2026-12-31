import { computed, inject, Injectable, signal } from '@angular/core';
import { Msg } from '../core/i18n/i18n.service';
import { Subject } from 'rxjs';
import {
  GameFilesService,
  RushLookup,
} from '../core/services/game-files.service';

/** A translated message: its key in the translation files and its values. */
export type Note = Msg;

/** A file chosen, waiting, in progress, sent or in error. */
export interface UploadRow {
  file: File;
  sent: number;
  /**
   * `checking`: the database is asked what it already knows; `existing`: the
   * same file was already in the tournament, it is reused; `duplicate`: the
   * same content is in another tournament, waiting for the user's decision.
   */
  state:
    | 'waiting'
    | 'checking'
    | 'sending'
    | 'done'
    | 'existing'
    | 'duplicate'
    | 'error';
  error: string;
  /** What the check found, shown next to the state. */
  note?: Note | null;
  /** Send even if the content already exists elsewhere. */
  force?: boolean;
  /** The duration the server read in the file received, in seconds. */
  duration?: number | null;
}

/** What is done with a file, from what the database knows of it. */
export type Decision =
  | { action: 'upload' }
  | { action: 'reuse'; name: string; note: Note }
  | { action: 'ask'; note: Note }
  | { action: 'refuse'; note: Note };

/**
 * Decides from the database: a same name with the same content (or unknown)
 * is reused, a same name with another content is refused; a same content
 * under another name of the tournament is reused under that name; a same
 * content in another tournament asks for confirmation. Without an answer
 * from the database, it is sent.
 */
/**
 * `otherNames`: reuse a file of the same content under another name of the
 * tournament. Not for a card: it expects its files under its names.
 */
export function decide(found: RushLookup | null, otherNames = true): Decision {
  if (!found) return { action: 'upload' };
  const sameName = found.same_name;
  // Partly received: its upload resumes where it stands.
  if (sameName?.status === 'partial') return { action: 'upload' };
  if (sameName) {
    if (sameName.same_content === false) {
      return {
        action: 'refuse',
        note: { key: 'upload.nameTaken' },
      };
    }
    return {
      action: 'reuse',
      name: found.name,
      note: {
        key:
          sameName.status === 'uploading'
            ? 'upload.reusedOnItsWay'
            : 'upload.reusedInFolder',
      },
    };
  }
  const here = found.matches.find((match) => match.same_tournament);
  if (here && otherNames) {
    return {
      action: 'reuse',
      name: here.name,
      note: { key: 'upload.reusedSameContent', params: { name: here.name } },
    };
  }
  const elsewhere = found.matches.filter((match) => !match.same_tournament);
  if (elsewhere.length) {
    const where = elsewhere
      .map((match) => `${match.tournament} (${match.name})`)
      .join(', ');
    return {
      action: 'ask',
      note: { key: 'upload.presentIn', params: { where } },
    };
  }
  return { action: 'upload' };
}

/** An upload queue: where its files go, and under which name. */
export interface UploadSettings {
  /** The `self` link of the tournament receiving the rushes. */
  tournamentUrl: string;
  /** Reuse a file of the same content already there under another name. */
  reuseOtherNames: boolean;
}

/**
 * Files to send into a tournament's `rushs` folder, one at a time, chunk by
 * chunk. Before each upload, the database says whether the same name or
 * the same content already exists (see `decide`). Each file keeps the name
 * it will have on the server, set when it is added.
 */
/** A file of the queue, with its name on the server. */
export type QueuedRow = UploadRow & { target: string };

export class UploadQueue {
  readonly rows = signal<QueuedRow[]>([]);
  /** The server name of each file received or reused. */
  readonly uploaded = new Subject<string>();
  /** Files are waiting or going. */
  readonly active = computed(() =>
    this.rows().some((row) =>
      ['waiting', 'checking', 'sending'].includes(row.state),
    ),
  );
  /** Where the queue stands: files done, total, bytes sent. */
  readonly summary = computed(() => {
    const rows = this.rows();
    const finished = rows.filter(
      (row) => row.state === 'done' || row.state === 'existing',
    ).length;
    const size = rows.reduce((sum, row) => sum + row.file.size, 0);
    const sent = rows.reduce((sum, row) => sum + row.sent, 0);
    return {
      finished,
      total: rows.length,
      errors: rows.filter((row) => row.state === 'error').length,
      percent: size ? Math.floor((100 * sent) / size) : 0,
    };
  });

  private running = false;
  private cancelled = new Set<File>();

  constructor(
    public settings: UploadSettings,
    private service: GameFilesService,
  ) {}

  /**
   * Puts files into the queue, each under its name on the server; a file
   * already in the queue does not go back in: it is not sent twice. A file
   * waiting for a confirmation, or in error, goes again.
   */
  add(files: File[], targetOf: (file: File) => string, force = false): void {
    const again = new Set(files.map(targetOf));
    this.rows.update((rows) =>
      rows.map((row) =>
        again.has(row.target) &&
        (row.state === 'duplicate' || row.state === 'error')
          ? {
              ...row,
              file: files.find((f) => targetOf(f) === row.target) ?? row.file,
              state: 'waiting' as const,
              error: '',
              note: null,
              force: force || row.force,
            }
          : row,
      ),
    );
    const listed = new Set(this.rows().map((row) => row.target));
    const fresh = files
      .map((file) => ({ file, target: targetOf(file) }))
      .filter(({ target }) => !listed.has(target))
      .map(({ file, target }) => ({
        file,
        target,
        sent: 0,
        state: 'waiting' as const,
        error: '',
        // Send even if the same file is already there: without asking.
        force,
      }));
    this.rows.update((rows) => [...rows, ...fresh]);
    void this.run();
  }

  /** The server names of the queue's files. */
  has(target: string): boolean {
    return this.rows().some((row) => row.target === target);
  }

  /** Sends a file whose content is already in another tournament. */
  sendAnyway(row: UploadRow): void {
    this.patch(row.file, { state: 'waiting', force: true, note: null });
    void this.run();
  }

  retry(row: UploadRow): void {
    this.patch(row.file, { state: 'waiting', error: '', note: null });
    void this.run();
  }

  /**
   * Removes a file from the queue; the server throws away what it already
   * has. An upload in progress stops after its chunk, then cleans up itself.
   */
  cancel(row: UploadRow & { target: string }): void {
    this.cancelled.add(row.file);
    this.rows.update((rows) => rows.filter((r) => r.file !== row.file));
    if (row.state === 'error') {
      this.service
        .cancelUpload(this.settings.tournamentUrl, row.target)
        .subscribe();
    }
  }

  /** Sends the waiting files, one at a time. */
  private async run(): Promise<void> {
    if (this.running) return;
    this.running = true;
    try {
      let next: QueuedRow | undefined;
      while ((next = this.rows().find((row) => row.state === 'waiting'))) {
        await this.send(next);
      }
    } finally {
      this.running = false;
    }
  }

  private async send(row: UploadRow & { target: string }): Promise<void> {
    const url = this.settings.tournamentUrl;
    const { file, target } = row;
    try {
      if (!row.force) {
        this.patch(file, { state: 'checking' });
        const decision = decide(
          await this.service.lookup(
            url,
            target,
            await this.service.quickFingerprint(file),
          ),
          this.settings.reuseOtherNames,
        );
        if (decision.action === 'reuse') {
          this.patch(file, {
            state: 'existing',
            sent: file.size,
            note: decision.note,
          });
          this.uploaded.next(decision.name);
          return;
        }
        if (decision.action === 'ask') {
          this.patch(file, { state: 'duplicate', note: decision.note });
          return;
        }
        if (decision.action === 'refuse') {
          this.patch(file, { state: 'error', error: '', note: decision.note });
          return;
        }
      }
      this.patch(file, { state: 'sending' });
      const { name, existed, duration } = await this.service.uploadRush(
        url,
        file,
        (state) => this.patch(file, { sent: state.sent }),
        () => this.cancelled.has(file),
        target,
      );
      this.patch(file, {
        state: existed ? 'existing' : 'done',
        sent: file.size,
        duration,
      });
      this.uploaded.next(name);
    } catch (error) {
      if (this.cancelled.has(file)) {
        this.service.cancelUpload(url, target).subscribe();
        return;
      }
      this.patch(file, {
        state: 'error',
        error: error instanceof Error ? error.message : String(error),
      });
    }
  }

  private patch(file: File, change: Partial<UploadRow>): void {
    this.rows.update((rows) =>
      rows.map((row) => (row.file === file ? { ...row, ...change } : row)),
    );
  }
}

/**
 * The app's upload queues, kept while the tab lives: an upload goes on, and
 * shows, when going from one page to another. Closing or reloading the tab
 * during an upload asks the browser for confirmation.
 */
@Injectable({ providedIn: 'root' })
export class UploadQueues {
  private service = inject(GameFilesService);
  private readonly queues = signal(new Map<string, UploadQueue>());

  /** An upload is in progress somewhere. */
  readonly active = computed(() =>
    [...this.queues().values()].some((queue) => queue.active()),
  );

  constructor() {
    if (typeof window !== 'undefined') {
      window.addEventListener('beforeunload', (event) => {
        if (!this.active()) return;
        // Le navigateur demande de confirmer : l'envoi s'arreterait.
        event.preventDefault();
        event.returnValue = '';
      });
    }
  }

  /** The queue of a key (`card-12`), created on first request. */
  get(key: string, settings: UploadSettings): UploadQueue {
    let queue = this.queues().get(key);
    if (!queue) {
      queue = new UploadQueue(settings, this.service);
      this.queues.update((all) => new Map(all).set(key, queue!));
    } else {
      queue.settings = settings;
    }
    return queue;
  }

  /** The queue of a key, if it exists. */
  find(key: string): UploadQueue | undefined {
    return this.queues().get(key);
  }
}

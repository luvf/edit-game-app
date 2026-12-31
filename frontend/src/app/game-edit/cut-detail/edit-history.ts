import { computed, signal } from '@angular/core';

/**
 * The history of a cut's changes, for Ctrl+Z and Ctrl+Shift+Z.
 *
 * It keeps snapshots, not operations: the cut fits in a few kilobytes of
 * JSON, and a snapshot is restored without knowing anything of what changed
 * it — a typed timecode, a removed row, a « Fix », an applied re-decoding.
 *
 * Close changes merge into one: typing « 1234 » in a timecode sends four
 * changes, which a single Ctrl+Z must undo.
 */
export class EditHistory {
  private undoStack: string[] = [];
  private redoStack: string[] = [];
  private current: string | null = null;
  private lastAt = Number.NEGATIVE_INFINITY;
  private readonly sizes = signal({ undo: 0, redo: 0 });
  readonly canUndo = computed(() => this.sizes().undo > 0);
  readonly canRedo = computed(() => this.sizes().redo > 0);

  constructor(
    private readonly limit = 200,
    private readonly mergeMs = 700,
  ) {}

  /** Starts again from `snapshot`, with nothing to undo: a cut just opened. */
  reset(snapshot: string): void {
    this.undoStack = [];
    this.redoStack = [];
    this.current = snapshot;
    this.lastAt = Number.NEGATIVE_INFINITY;
    this.publish();
  }

  /**
   * Records the state after a change. Returns `false` when nothing changed.
   *
   * `merge` false keeps the change apart even if it closely follows the
   * previous one: a gesture that is not a keystroke.
   */
  record(snapshot: string, now = Date.now(), merge = true): boolean {
    if (snapshot === this.current) return false;
    const merged = merge && now - this.lastAt < this.mergeMs;
    if (this.current !== null && !merged) {
      this.undoStack.push(this.current);
      if (this.undoStack.length > this.limit) this.undoStack.shift();
    }
    this.current = snapshot;
    this.redoStack = [];
    this.lastAt = merge ? now : Number.NEGATIVE_INFINITY;
    this.publish();
    return true;
  }

  /** Rend l'etat d'avant, ou `null` s'il n'y a rien a defaire. */
  undo(): string | null {
    const previous = this.undoStack.pop();
    if (previous === undefined || this.current === null) return null;
    this.redoStack.push(this.current);
    return this.moveTo(previous);
  }

  /** Rend l'etat defait en dernier, ou `null`. */
  redo(): string | null {
    const next = this.redoStack.pop();
    if (next === undefined || this.current === null) return null;
    this.undoStack.push(this.current);
    return this.moveTo(next);
  }

  private moveTo(snapshot: string): string {
    this.current = snapshot;
    // A keystroke right after a Ctrl+Z does not merge into what was undone.
    this.lastAt = Number.NEGATIVE_INFINITY;
    this.publish();
    return snapshot;
  }

  private publish(): void {
    this.sizes.set({
      undo: this.undoStack.length,
      redo: this.redoStack.length,
    });
  }
}

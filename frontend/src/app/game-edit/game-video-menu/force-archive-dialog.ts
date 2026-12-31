import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { ButtonModule } from 'primeng/button';
import { TranslocoPipe } from '@jsverse/transloco';
import { DynamicDialogConfig, DynamicDialogRef } from 'primeng/dynamicdialog';

/** What the server answered when refusing the archive (409). */
export type ArchiveConflict = {
  detail?: string;
  /**
   * False when a rush is missing: an archive is only redone from the rushes,
   * the server would refuse to force.
   */
  rushes_on_disk?: boolean;
};

/**
 * Asks whether to force an archive the server refused: there is already
 * one, or an archive render is waiting in the queue. Closes on `true` to
 * force.
 */
@Component({
  selector: 'app-force-archive-dialog',
  imports: [ButtonModule, TranslocoPipe],
  template: `
    <p>{{ 'videoMenu.forceAlready' | transloco }}</p>
    <p>{{ 'videoMenu.forceExplain' | transloco }}</p>
    @if (conflict.detail) {
      <p class="detail">
        {{ 'videoMenu.server' | transloco: { detail: conflict.detail } }}
      </p>
    }
    <div class="actions">
      <button pButton type="button" [text]="true" (click)="ref.close(false)">
        {{ 'common.cancel' | transloco }}
      </button>
      <button pButton type="button" severity="danger" (click)="ref.close(true)">
        {{ 'videoMenu.force' | transloco }}
      </button>
    </div>
  `,
  styles: `
    .detail {
      font-size: 0.85rem;
      color: var(--p-text-muted-color);
    }
    .actions {
      display: flex;
      justify-content: flex-end;
      gap: 8px;
      margin-top: 8px;
    }
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ForceArchiveDialogComponent {
  protected readonly ref = inject(DynamicDialogRef);
  protected readonly conflict: ArchiveConflict =
    inject(DynamicDialogConfig).data ?? {};
}

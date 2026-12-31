import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  inject,
  input,
  signal,
  viewChild,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ButtonModule } from 'primeng/button';
import { DialogService } from 'primeng/dynamicdialog';
import { Popover, PopoverModule } from 'primeng/popover';
import { SelectModule } from 'primeng/select';
import { Game } from '../../core/models/models';
import { GamesService } from '../../core/services/misc-hateoas-models.service';
import { renderPresets } from '../../core/services/preset-service';
import {
  ArchiveConflict,
  ForceArchiveDialogComponent,
} from './force-archive-dialog';
import { TranslocoPipe } from '@jsverse/transloco';
import { I18nService } from '../../core/i18n/i18n.service';

/**
 * A game's Video menu: generate the proxy in a quality, create the archive.
 * Laid under the player, next to the playback quality choice: that is where
 * one notices a quality is missing.
 */
@Component({
  selector: 'app-game-video-menu',
  standalone: true,
  imports: [
    TranslocoPipe,
    FormsModule,
    PopoverModule,
    SelectModule,
    ButtonModule,
  ],
  // The « force the archive » dialog opens through this service.
  providers: [DialogService],
  templateUrl: './game-video-menu.html',
  styleUrl: './game-video-menu.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class GameVideoMenuComponent {
  readonly game = input<Game | null | undefined>(null);

  readonly open = signal(false);
  /** What the last request gave, shown in the menu. */
  readonly message = signal<{ text: string; error: boolean } | null>(null);
  proxyQuality = signal<'low' | 'medium' | 'high'>('medium');

  protected readonly renderPresets = renderPresets;
  private readonly i18n = inject(I18nService);
  private readonly panel = viewChild.required<Popover>('panel');
  private readonly trigger = viewChild.required('trigger', {
    read: ElementRef,
  });

  private gamesService = inject(GamesService);
  private dialog = inject(DialogService);

  toggle(event: Event): void {
    this.message.set(null);
    this.panel().toggle(event);
  }

  close(): void {
    this.panel().hide();
  }

  /** Queues the proxy render, in the chosen quality. */
  onGenerateProxy(): void {
    const current = this.game();
    if (!current) return;
    const quality = this.proxyQuality();
    const label =
      renderPresets.find((preset) => preset.value === quality)?.label ??
      quality;
    this.gamesService.generateProxy(current, { quality }).subscribe({
      next: () =>
        this.message.set({
          text: this.i18n.t('videoMenu.proxyQueued', { label }),
          error: false,
        }),
      error: (e) => {
        console.error('Proxy generation failed', e);
        this.message.set({
          text: e?.error?.error ?? this.i18n.t('videoMenu.proxyFailed'),
          error: true,
        });
      },
    });
  }

  /**
   * Queues the archive render. The server refuses if there is already one
   * (409): a window then offers to force, only if the rushes are there — an
   * archive is only redone from them.
   */
  onCreateArchive(force = false): void {
    const current = this.game();
    if (!current) return;
    this.gamesService.create_archive(current, { force }).subscribe({
      next: (response: unknown) =>
        this.message.set({
          text:
            (response as { detail?: string } | null)?.detail ??
            this.i18n.t('videoMenu.archiveQueued'),
          error: false,
        }),
      error: (e) => {
        const conflict = e?.error as ArchiveConflict | undefined;
        if (e?.status === 409 && !force && conflict?.rushes_on_disk) {
          this.askToForce(conflict);
          return;
        }
        if (e?.status === 409 && conflict?.rushes_on_disk === false) {
          this.message.set({
            text: this.i18n.t('videoMenu.archiveNoRushes'),
            error: true,
          });
          return;
        }
        console.error('Archive creation failed', e);
        this.message.set({
          text: e?.error?.detail ?? this.i18n.t('videoMenu.archiveFailed'),
          error: true,
        });
      },
    });
  }

  private askToForce(conflict: ArchiveConflict): void {
    this.close();
    this.dialog
      .open(ForceArchiveDialogComponent, {
        header: this.i18n.t('videoMenu.forceHeader'),
        data: conflict,
        modal: true,
        closable: true,
        width: '28rem',
      })
      ?.onClose.subscribe((forced) => {
        if (!forced) return;
        // Opens the menu again under its button, to read the answer there.
        this.panel().show(null, this.trigger().nativeElement);
        this.onCreateArchive(true);
      });
  }
}

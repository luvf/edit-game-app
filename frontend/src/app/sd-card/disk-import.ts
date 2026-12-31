import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  output,
  signal,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ButtonModule } from 'primeng/button';
import { CheckboxModule } from 'primeng/checkbox';
import { InputNumberModule } from 'primeng/inputnumber';
import { InputTextModule } from 'primeng/inputtext';
import { Tournament } from '../core/models/models';
import { CardService, DiskTake } from '../core/services/card.service';
import { errorDetail } from '../core/services/game-files.service';
import { clock } from '../game-edit/game-segment';
import { gigabytes } from '../game-files/game-files';
import { dayNumber, suggestedOffset, Take } from './card-plan';
import { TranslocoPipe } from '@jsverse/transloco';
import { I18nService } from '../core/i18n/i18n.service';

/**
 * The days of the takes found, as for a card: from the camera clock, moved
 * by whole days when it falls outside the tournament; at least 1.
 */
export function diskDays(takes: DiskTake[], tournamentDate: string): number[] {
  const asTakes = takes.map(
    (take) =>
      ({
        take: take.take,
        files: [],
        recordedAt: take.recorded_at ? new Date(take.recorded_at) : null,
        duration: take.duration,
        size: take.size,
      }) as Take,
  );
  const offset = suggestedOffset(asTakes, tournamentDate) ?? 0;
  return asTakes.map((take) =>
    Math.max(dayNumber(take.recordedAt, offset, tournamentDate), 1),
  );
}

/**
 * The rushes dropped by hand into the tournament's folder: the takes no
 * card has are searched, which to import is chosen, with their day and
 * field, and they become a card whose files are already in place. The
 * server analyses them; their games are validated like a card's.
 */
@Component({
  selector: 'app-disk-import',
  imports: [
    FormsModule,
    ButtonModule,
    CheckboxModule,
    InputNumberModule,
    InputTextModule,
    TranslocoPipe,
  ],
  templateUrl: './disk-import.html',
  styleUrl: './card-panel.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class DiskImportComponent {
  readonly tournament = input.required<Tournament>();
  /** A card was made: the page reloads its cards. */
  readonly imported = output<void>();

  private readonly i18n = inject(I18nService);
  readonly found = signal<DiskTake[] | null>(null);
  readonly searching = signal(false);
  readonly importing = signal(false);
  readonly error = signal('');
  readonly name = signal('');
  readonly field = signal(1);
  /** Les prises cochees, par rang. */
  readonly chosen = signal(new Set<number>());
  /** The days and fields changed by hand, by rank. */
  readonly days = signal<Record<number, number>>({});
  readonly fields = signal<Record<number, number>>({});

  protected readonly clock = clock;
  protected readonly gigabytes = gigabytes;
  private cardService = inject(CardService);

  /** The day of each take: computed, unless it was changed. */
  readonly takeDays = computed(() => {
    const found = this.found() ?? [];
    const computed = diskDays(found, this.tournament().date ?? '');
    return found.map((_, i) => this.days()[i] ?? computed[i]);
  });

  search(): void {
    this.searching.set(true);
    this.error.set('');
    this.cardService.disk(this.tournament().pk).subscribe({
      next: (takes) => {
        this.searching.set(false);
        this.found.set(takes);
        this.chosen.set(new Set(takes.map((_, i) => i)));
        this.days.set({});
        this.fields.set({});
      },
      error: (error) => {
        this.searching.set(false);
        this.error.set(errorDetail(error));
      },
    });
  }

  setDay(index: number, day: number | null): void {
    this.days.update((all) => ({ ...all, [index]: day ?? 1 }));
  }

  fieldOf(index: number): number {
    return this.fields()[index] ?? this.field();
  }

  setField(index: number, field: number | null): void {
    this.fields.update((all) => ({ ...all, [index]: field ?? 0 }));
  }

  toggle(index: number, on: boolean): void {
    this.chosen.update((all) => {
      const next = new Set(all);
      if (on) next.add(index);
      else next.delete(index);
      return next;
    });
  }

  toggleAll(on: boolean): void {
    const found = this.found() ?? [];
    this.chosen.set(on ? new Set(found.map((_, i) => i)) : new Set());
  }

  /** The chapters of a take, and the games already reading them. */
  details(take: DiskTake): string {
    return take.files
      .map(
        (f) =>
          `${f.name}${f.duration ? ` · ${clock(f.duration)}` : ''}` +
          (f.games.length
            ? ' · ' +
              this.i18n.t('diskImport.alreadyIn', { games: f.games.join(', ') })
            : '') +
          (f.error ? ` · ${f.error}` : ''),
      )
      .join('\n');
  }

  usedBy(take: DiskTake): string[] {
    return [...new Set(take.files.flatMap((f) => f.games))];
  }

  importChosen(): void {
    const found = this.found() ?? [];
    const takes = found
      .map((take, i) => ({ take, i }))
      .filter(({ i }) => this.chosen().has(i))
      .map(({ take, i }) => ({
        files: take.files.map((f) => f.name),
        day_number: this.takeDays()[i],
        field_number: this.fieldOf(i),
      }));
    if (!takes.length) return;
    this.importing.set(true);
    this.cardService
      .importDisk({
        tournament: this.tournament().pk,
        name: this.name().trim(),
        field_number: this.field(),
        takes,
      })
      .subscribe({
        next: () => {
          this.importing.set(false);
          this.found.set(null);
          this.imported.emit();
        },
        error: (error) => {
          this.importing.set(false);
          this.error.set(errorDetail(error));
        },
      });
  }
}

import {
  Component,
  EventEmitter,
  Output,
  inject,
  signal,
  viewChild,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ButtonModule } from 'primeng/button';
import { InputTextModule } from 'primeng/inputtext';
import { Popover, PopoverModule } from 'primeng/popover';
import { Team } from '../../core/models/models';
import { TeamService } from '../../core/services/misc-hateoas-models.service';
import { TranslocoPipe } from '@jsverse/transloco';
import { I18nService } from '../../core/i18n/i18n.service';

/** Longest length of a short name, that of the server model. */
const SHORT_NAME_LENGTH = 10;

/**
 * A short name proposed from the name: the initials of the words when there
 * are several, otherwise the start of the word. Only a proposal, editable.
 */
export function suggestShortName(name: string): string {
  const words = name
    .split(/[\s\-_'’.!]+/)
    .map((word) => word.trim())
    .filter(Boolean);
  if (words.length === 0) return '';
  if (words.length === 1) return words[0].slice(0, SHORT_NAME_LENGTH);
  return words
    .map((word) => word[0])
    .join('')
    .toUpperCase()
    .slice(0, SHORT_NAME_LENGTH);
}

/** The server's validation errors, as one readable line. */
function describeError(error: any, fallback: string): string {
  const body = error?.error;
  if (body && typeof body === 'object') {
    const messages = Object.entries(body).map(
      ([field, value]) =>
        `${field} : ${Array.isArray(value) ? value.join(', ') : value}`,
    );
    if (messages.length) return messages.join(' — ');
  }
  return error?.message ? String(error.message) : fallback;
}

/**
 * A « + » button that opens a bubble to create a team.
 *
 * The logo is optional: a team without a logo gets one generated at render
 * time, and it can be added later. No more need for a dummy team whose name
 * is fixed by hand.
 */
@Component({
  selector: 'app-team-create',
  standalone: true,
  imports: [
    TranslocoPipe,
    FormsModule,
    PopoverModule,
    ButtonModule,
    InputTextModule,
  ],
  templateUrl: './team-create.html',
  styleUrl: './team-create.css',
})
export class TeamCreateComponent {
  /** L'equipe creee, telle que le serveur l'a renvoyee. */
  @Output() created = new EventEmitter<Team>();

  protected readonly shortNameLength = SHORT_NAME_LENGTH;
  readonly open = signal(false);
  readonly pending = signal(false);
  readonly error = signal<string | null>(null);

  name = '';
  shortName = '';
  logo: File | null = null;

  private teamService = inject(TeamService);
  private readonly panel = viewChild.required<Popover>('panel');
  private readonly i18n = inject(I18nService);

  /**
   * Opens or closes the bubble. Laid in a team's field, the click would
   * otherwise focus that field and open its list over the bubble.
   */
  toggle(event: Event): void {
    event.stopPropagation();
    this.error.set(null);
    this.panel().toggle(event);
  }

  close(): void {
    this.panel().hide();
  }

  /** Proposes a short name as long as nobody typed one. */
  onNameChange(name: string): void {
    const previous = suggestShortName(this.name);
    this.name = name;
    if (!this.shortName || this.shortName === previous) {
      this.shortName = suggestShortName(name);
    }
  }

  onLogoSelected(event: Event): void {
    this.logo = (event.target as HTMLInputElement | null)?.files?.[0] ?? null;
  }

  create(): void {
    const name = this.name.trim();
    if (!name) {
      this.error.set(this.i18n.t('team.nameRequired'));
      return;
    }
    const shortName = (this.shortName.trim() || suggestShortName(name)).slice(
      0,
      SHORT_NAME_LENGTH,
    );
    const form = new FormData();
    form.append('name', name);
    form.append('short_name', shortName);
    if (this.logo) form.append('image', this.logo);

    this.pending.set(true);
    this.error.set(null);
    this.teamService.post(form as unknown as Partial<Team>).subscribe({
      next: (team) => {
        this.pending.set(false);
        this.created.emit(team);
        this.name = '';
        this.shortName = '';
        this.logo = null;
        this.close();
      },
      error: (e) => {
        this.pending.set(false);
        this.error.set(describeError(e, this.i18n.t('team.createFailed')));
      },
    });
  }
}

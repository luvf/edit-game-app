import { TranslocoPipe } from '@jsverse/transloco';
import {
  Component,
  EventEmitter,
  inject,
  OnInit,
  Output,
  signal,
} from '@angular/core';
import { TournamentService } from '../core/services/tournament.service';
import { Tournament } from '../core/models/models';
import { FormsModule } from '@angular/forms';
import { ButtonModule } from 'primeng/button';
import { InputTextModule } from 'primeng/inputtext';
import { ColorPickerModule } from 'primeng/colorpicker';
import { errorDetail } from '../core/services/game-files.service';

/** The folder a tournament gets when none is given: `2026_04_18_jop`. */
export function suggestedDir(date: string, shortName: string): string {
  const name = shortName
    .trim()
    .replace(/\s+/g, '_')
    .replace(/[^\p{L}\p{N}_-]/gu, '');
  return [date.replaceAll('-', '_'), name].filter(Boolean).join('_');
}

@Component({
  selector: 'app-create-tournament',
  standalone: true,
  imports: [
    TranslocoPipe,
    FormsModule,
    ButtonModule,
    InputTextModule,
    ColorPickerModule,
  ],
  templateUrl: './create-tournament.html',
  styleUrl: './create-tournament.css',
})
export class CreateTournament implements OnInit {
  @Output() tournamentCreated = new EventEmitter<Tournament | null>();

  form = {
    name: '',
    short_name: '',
    date: this.todayIso(),
    place: '',
    JTR: '',
    tugeny_link: '',
    color: '#000000',
    tournament_dir: '',
  };
  /** What the server refused, shown under the form. */
  readonly error = signal<string | null>(null);
  private tournamentService = inject(TournamentService);

  get suggestion(): string {
    return suggestedDir(this.form.date, this.form.short_name);
  }

  ngOnInit(): void {
    this.form.date = this.todayIso();
  }

  onCreateTournament(): void {
    this.form.color = this.normalizeHexColor(this.form.color);
    const payload = {
      name: this.form.name.trim(),
      short_name: this.form.short_name.trim(),
      date: this.form.date,
      place: this.form.place.trim(),
      JTR: this.form.JTR.trim(),
      tugeny_link: this.form.tugeny_link.trim(),
      color: this.form.color || '#000000',
      tournament_dir: this.form.tournament_dir.trim() || this.suggestion,
    } as Partial<Tournament>;
    if (!payload.name || !payload.place || !payload.date) {
      return;
    }

    this.error.set(null);
    this.tournamentService.post(payload as any).subscribe({
      next: (created) => {
        this.form = {
          name: '',
          short_name: '',
          date: this.todayIso(),
          place: '',
          JTR: '',
          tugeny_link: '',
          color: '#000000',
          tournament_dir: '',
        };
        this.tournamentCreated.emit(created);
      },
      error: (e) => {
        console.error('create tournament failed', e);
        this.error.set(errorDetail(e));
      },
    });
  }

  private normalizeHexColor(value: string): string {
    const raw = String(value ?? '').trim();
    const cleaned = raw.startsWith('#') ? raw.slice(1) : raw;
    if (/^[0-9a-fA-F]{6}$/.test(cleaned)) {
      return `#${cleaned.toUpperCase()}`;
    }
    return '#000000';
  }

  private todayIso(): string {
    const now = new Date();
    const year = now.getFullYear();
    const month = `${now.getMonth() + 1}`.padStart(2, '0');
    const day = `${now.getDate()}`.padStart(2, '0');
    return `${year}-${month}-${day}`;
  }
}

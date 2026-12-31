import {
  Component,
  computed,
  inject,
  Input,
  OnInit,
  signal,
} from '@angular/core';
import { CommonModule } from '@angular/common';
import { SliderModule } from 'primeng/slider';
import { ButtonModule } from 'primeng/button';

import {
  FormGroup,
  FormGroupDirective,
  ReactiveFormsModule,
} from '@angular/forms';
import { TeamSelectComponent } from '../team-select/team-select';
import { FramePickerComponent } from './frame-picker/frame-picker';
import { TeamCreateComponent } from '../../game-edit/team-create/team-create';
import { Team, Video, VideoMetadata } from '../../core/models/models';
import { TeamService } from '../../core/services/misc-hateoas-models.service';
import { TranslocoPipe } from '@jsverse/transloco';
import { AppNumberPipe } from '../../core/i18n/locale.pipes';

@Component({
  selector: 'app-miniature-builder',
  standalone: true,
  imports: [
    CommonModule,
    TranslocoPipe,
    AppNumberPipe,
    SliderModule,
    ButtonModule,
    TeamSelectComponent,
    TeamCreateComponent,
    FramePickerComponent,
    ReactiveFormsModule,
  ],
  templateUrl: './miniature-builder.html',
  styleUrl: './miniature-builder.css',
})
export class MiniatureBuilder implements OnInit {
  @Input() videoMetadata = signal<VideoMetadata | null>(null);
  @Input() formGroupName!: string;

  /** The published render, embedded in the metadata, with its files. */
  readonly renderVideo = computed(
    () => (this.videoMetadata()?._embedded?.['video'] as Video) ?? null,
  );

  teams_logos = signal<Team[]>([]);
  teamByUrl = signal<Record<string, Team>>({});
  miniatureBuilderForm!: FormGroup;
  private gameFormGroup: FormGroupDirective = inject(FormGroupDirective);

  private teamLogoService = inject(TeamService);

  constructor() {}

  ngOnInit(): void {
    this.loadTeams();
    this.miniatureBuilderForm = this.gameFormGroup.control.get(
      this.formGroupName,
    ) as FormGroup;
  }

  viewportValue(name: string, fallback: number): number {
    const value = this.miniatureBuilderForm.get(['viewport', name])?.value;
    return typeof value === 'number' ? value : fallback;
  }

  setViewport(name: string, value: number): void {
    this.miniatureBuilderForm.get(['viewport', name])?.setValue(value);
  }

  /**
   * Swaps team1 and team2 selections in the form.
   */
  onSwapTeams() {
    this.miniatureBuilderForm.patchValue({
      team1: this.miniatureBuilderForm.get('team2')?.value,
      team2: this.miniatureBuilderForm.get('team1')?.value,
    });
  }

  /**
   * Adds a team just created from the "+" bubble and selects it in its slot.
   */
  onTeamCreated(slot: 'team1' | 'team2', team: Team) {
    this.teams_logos.set(
      [...this.teams_logos(), team].sort((a, b) =>
        (a.name ?? '').localeCompare(b.name ?? ''),
      ),
    );
    const href = team._links?.self?.href;
    if (!href) return;
    this.teamByUrl.set({ ...this.teamByUrl(), [href]: team });
    this.miniatureBuilderForm.get(slot)?.setValue(href);
  }

  /**
   * Loads all team logos and builds an index keyed by their self href.
   * Initializes teams_logos and teamByUrl signals.
   */
  private loadTeams(): void {
    this.teamLogoService.list().subscribe({
      next: (teams) => {
        this.teams_logos.set(teams);
        const map: Record<string, Team> = {};
        for (const t of teams) {
          const href = (t as Team)?._links?.self?.href;
          if (href) map[href] = t;
        }
        this.teamByUrl.set(map);
      },
      error: (e) => {
        console.error('Loading the teams failed', e);
        this.teams_logos.set([]);
        this.teamByUrl.set({});
      },
      complete: () => null,
    });
  }
}

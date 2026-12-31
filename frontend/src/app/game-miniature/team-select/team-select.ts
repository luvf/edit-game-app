import { Component, computed, forwardRef, Input, signal } from '@angular/core';
import {
  ControlValueAccessor,
  FormsModule,
  NG_VALUE_ACCESSOR,
} from '@angular/forms';
import { SelectModule } from 'primeng/select';
import { Team } from '../../core/models/models';
import { TranslocoPipe } from '@jsverse/transloco';

/** A choice of the list: the name shown, the team's link as the value. */
export type TeamOption = { label: string; value: string };

/** The teams as choices, sorted by name; those without a link are left out. */
export function teamOptions(teams: Team[]): TeamOption[] {
  return teams
    .filter((team) => team._links?.self?.href)
    .map((team) => ({
      label: team.name ?? '',
      value: team._links?.self?.href ?? '',
    }))
    .sort((a, b) => a.label.localeCompare(b.label));
}

/**
 * Choose a team, by typing part of its name. The field's value is the
 * team's link. A button slipped in by the parent (create a team) goes next
 * to it.
 */
@Component({
  selector: 'app-team-select',
  standalone: true,
  templateUrl: './team-select.html',
  styleUrl: './team-select.css',
  imports: [TranslocoPipe, FormsModule, SelectModule],
  providers: [
    {
      provide: NG_VALUE_ACCESSOR,
      useExisting: forwardRef(() => TeamSelectComponent),
      multi: true,
    },
  ],
})
export class TeamSelectComponent implements ControlValueAccessor {
  private readonly teamList = signal<Team[]>([]);
  @Input() set teams(value: Team[] | null) {
    this.teamList.set(value ?? []);
  }
  @Input() label = '';
  readonly options = computed(() => teamOptions(this.teamList()));
  value: string | null = null;
  disabled = false;

  writeValue(value: string | null): void {
    this.value = value ?? null;
  }

  registerOnChange(fn: (value: string | null) => void): void {
    this.onChange = fn;
  }

  registerOnTouched(fn: () => void): void {
    this.onTouched = fn;
  }

  setDisabledState(isDisabled: boolean): void {
    this.disabled = isDisabled;
  }

  onSelect(value: string | null): void {
    this.value = value ?? null;
    this.onChange(this.value);
    this.onTouched();
  }

  private onChange: (value: string | null) => void = () => {};

  private onTouched: () => void = () => {};
}

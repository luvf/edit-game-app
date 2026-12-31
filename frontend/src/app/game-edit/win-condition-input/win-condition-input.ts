import {
  ChangeDetectionStrategy,
  Component,
  input,
  output,
  signal,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { AutoCompleteModule } from 'primeng/autocomplete';
import { sortedWinConditions } from '../match-conditions';

/**
 * A game's short condition: free input, with the usual conditions as
 * suggestions. The arrow always shows all the conditions, not only those
 * starting like the value already there; while typing, the matching ones go
 * first.
 */
@Component({
  selector: 'app-win-condition-input',
  imports: [FormsModule, AutoCompleteModule],
  template: `
    <p-autocomplete
      [ngModel]="value()"
      (ngModelChange)="valueChange.emit($event ?? '')"
      [suggestions]="suggestions()"
      (completeMethod)="complete($event.query)"
      [dropdown]="true"
      dropdownMode="blank"
      [forceSelection]="false"
      [placeholder]="placeholder()"
      [maxlength]="30"
      [inputStyleClass]="inputClass()"
      appendTo="body"
    />
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    :host ::ng-deep .p-autocomplete {
      display: flex;
      width: 100%;
    }
    :host ::ng-deep .p-autocomplete-input {
      flex: 1 1 auto;
      width: 100%;
      min-width: 0;
    }
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class WinConditionInputComponent {
  readonly value = input('');
  readonly placeholder = input('1a10');
  readonly inputClass = input('');
  readonly valueChange = output<string>();

  readonly suggestions = signal<string[]>([]);

  complete(query: string): void {
    this.suggestions.set(sortedWinConditions(query ?? ''));
  }
}

import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router } from '@angular/router';
import { TranslocoPipe } from '@jsverse/transloco';
import { ButtonModule } from 'primeng/button';
import { DialogModule } from 'primeng/dialog';
import { PasswordModule } from 'primeng/password';
import { AuthService } from './auth.service';

/**
 * Asks for the password again over the page whose session ended: nothing
 * typed on the page is lost, and the action that failed is sent again.
 */
@Component({
  selector: 'app-reauth-dialog',
  imports: [
    FormsModule,
    ButtonModule,
    DialogModule,
    PasswordModule,
    TranslocoPipe,
  ],
  template: `
    <p-dialog
      [visible]="auth.expired()"
      [modal]="true"
      [closable]="false"
      [draggable]="false"
      [header]="'auth.expiredTitle' | transloco"
      [style]="{ width: '24rem' }"
    >
      <form class="reauth" (ngSubmit)="submit()">
        <p>{{ 'auth.expiredText' | transloco }}</p>
        <strong>{{ auth.user()?.username }}</strong>
        <p-password
          name="password"
          autocomplete="current-password"
          [(ngModel)]="password"
          [feedback]="false"
          [toggleMask]="true"
          [fluid]="true"
          [placeholder]="'auth.password' | transloco"
        />
        @if (failed()) {
          <p class="reauth-error" role="alert">
            {{ 'auth.failed' | transloco }}
          </p>
        }
        <div class="reauth-buttons">
          <button
            pButton
            type="button"
            severity="secondary"
            [text]="true"
            (click)="giveUp()"
          >
            {{ 'auth.toLoginPage' | transloco }}
          </button>
          <button pButton type="submit" [disabled]="busy()">
            {{ 'auth.signIn' | transloco }}
          </button>
        </div>
      </form>
    </p-dialog>
  `,
  styles: `
    .reauth {
      display: flex;
      flex-direction: column;
      gap: 0.75rem;
    }
    .reauth p {
      margin: 0;
    }
    .reauth-error {
      color: var(--p-red-500);
    }
    .reauth-buttons {
      display: flex;
      justify-content: space-between;
    }
  `,
})
export class ReauthDialogComponent {
  protected readonly auth = inject(AuthService);
  private readonly router = inject(Router);

  protected password = '';
  protected readonly failed = signal(false);
  protected readonly busy = signal(false);

  protected submit(): void {
    const username = this.auth.user()?.username;
    if (!username) return;
    this.busy.set(true);
    this.failed.set(false);
    this.auth.login(username, this.password).subscribe({
      next: () => {
        this.password = '';
        this.busy.set(false);
      },
      error: () => {
        this.failed.set(true);
        this.busy.set(false);
      },
    });
  }

  protected giveUp(): void {
    this.password = '';
    this.auth.abandon();
    void this.router.navigate(['/login']);
  }
}

import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, Router } from '@angular/router';
import { TranslocoPipe } from '@jsverse/transloco';
import { ButtonModule } from 'primeng/button';
import { InputTextModule } from 'primeng/inputtext';
import { PasswordModule } from 'primeng/password';
import { AuthService } from '../core/auth/auth.service';

/** The page of the signed out: a name and a password. */
@Component({
  selector: 'app-login',
  imports: [
    FormsModule,
    ButtonModule,
    InputTextModule,
    PasswordModule,
    TranslocoPipe,
  ],
  template: `
    <form class="login" (ngSubmit)="submit()">
      <h1>{{ 'auth.title' | transloco }}</h1>
      <label>
        {{ 'auth.username' | transloco }}
        <input
          pInputText
          name="username"
          autocomplete="username"
          [(ngModel)]="username"
          required
        />
      </label>
      <label>
        {{ 'auth.password' | transloco }}
        <p-password
          name="password"
          autocomplete="current-password"
          [(ngModel)]="password"
          [feedback]="false"
          [toggleMask]="true"
          [fluid]="true"
          required
        />
      </label>
      @if (failed()) {
        <p class="login-error" role="alert">{{ 'auth.failed' | transloco }}</p>
      }
      <button pButton type="submit" [disabled]="busy()">
        {{ 'auth.signIn' | transloco }}
      </button>
    </form>
  `,
  styles: `
    .login {
      display: flex;
      flex-direction: column;
      gap: 1rem;
      max-width: 22rem;
      margin: 4rem auto;
    }
    label {
      display: flex;
      flex-direction: column;
      gap: 0.35rem;
    }
    .login-error {
      color: var(--p-red-500);
      margin: 0;
    }
  `,
})
export class LoginComponent {
  private readonly auth = inject(AuthService);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);

  protected username = '';
  protected password = '';
  protected readonly failed = signal(false);
  protected readonly busy = signal(false);

  protected submit(): void {
    this.busy.set(true);
    this.failed.set(false);
    this.auth.login(this.username, this.password).subscribe({
      next: () => {
        const next = this.route.snapshot.queryParamMap.get('next');
        // Only a page of this app: never an address that leaves it.
        void this.router.navigateByUrl(next?.startsWith('/') ? next : '/');
      },
      error: () => {
        this.failed.set(true);
        this.busy.set(false);
      },
    });
  }
}

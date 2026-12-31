import { Injectable, computed, inject, signal } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import {
  Observable,
  Subject,
  catchError,
  firstValueFrom,
  of,
  take,
  tap,
} from 'rxjs';

/** What the server says of the signed-in user. */
export type AuthUser = {
  username: string;
  is_admin: boolean;
  /** The rights held, see `accounts/rights.py`. */
  rights: string[];
};

const AUTH_URL = '/api/auth/';

/**
 * Who is signed in, and what they may do. The server decides (it refuses
 * what is not allowed); the front only hides what would be refused.
 */
@Injectable({ providedIn: 'root' })
export class AuthService {
  private readonly http = inject(HttpClient);
  private readonly _user = signal<AuthUser | null>(null);
  private loading: Promise<void> | null = null;

  private reauth: Subject<void> | null = null;

  /** The session ended while the user was on a page: asks to sign in again. */
  readonly expired = signal(false);
  readonly user = this._user.asReadonly();
  readonly signedIn = computed(() => this._user() !== null);

  /** Asks the server who is signed in, once; later calls wait for it. */
  load(): Promise<void> {
    this.loading ??= firstValueFrom(
      this.http.get<AuthUser>(`${AUTH_URL}me/`).pipe(
        catchError(() => of(null)),
        tap((user) => this._user.set(user)),
      ),
    ).then(() => undefined);
    return this.loading;
  }

  login(username: string, password: string): Observable<AuthUser> {
    return this.http
      .post<AuthUser>(`${AUTH_URL}login/`, { username, password })
      .pipe(tap((user) => this.set(user)));
  }

  logout(): Observable<unknown> {
    return this.http
      .post(`${AUTH_URL}logout/`, {})
      .pipe(tap(() => this.set(null)));
  }

  /**
   * The session ended (the server answered that nobody is signed in): the
   * page stays, a dialog asks for the password. Completes once the user is
   * back, so the request that failed can be sent again; errors if they give up.
   */
  waitForReauth(): Observable<void> {
    if (!this.reauth) {
      this.reauth = new Subject<void>();
      this.expired.set(true);
    }
    return this.reauth.pipe(take(1));
  }

  /** The user gives up signing in again: back to signed out. */
  abandon(): void {
    const waiting = this.reauth;
    this.set(null);
    waiting?.error(new Error('Signed out'));
  }

  /** Whether the user holds this right. */
  can(right: string): boolean {
    return this._user()?.rights.includes(right) ?? false;
  }

  private set(user: AuthUser | null): void {
    this._user.set(user);
    this.loading = Promise.resolve();
    const waiting = this.reauth;
    this.reauth = null;
    this.expired.set(false);
    if (user) waiting?.next();
  }
}

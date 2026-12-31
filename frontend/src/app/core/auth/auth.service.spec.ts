import { provideZonelessChangeDetection } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import {
  HttpTestingController,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { AuthService } from './auth.service';

describe('AuthService', () => {
  let auth: AuthService;
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
      ],
    });
    auth = TestBed.inject(AuthService);
    http = TestBed.inject(HttpTestingController);
  });

  it('is signed out when the server says nobody is signed in', async () => {
    const loaded = auth.load();
    http
      .expectOne('/api/auth/me/')
      .flush({ detail: 'no' }, { status: 403, statusText: 'Forbidden' });
    await loaded;
    expect(auth.signedIn()).toBe(false);
    expect(auth.can('edit_content')).toBe(false);
  });

  it('asks the server once', async () => {
    const first = auth.load();
    const second = auth.load();
    http
      .expectOne('/api/auth/me/')
      .flush({ username: 'ed', is_admin: false, rights: ['edit_content'] });
    await Promise.all([first, second]);
    expect(auth.user()?.username).toBe('ed');
  });

  it('knows the rights of the user after the login', () => {
    auth.login('ed', 'pw').subscribe();
    http
      .expectOne('/api/auth/login/')
      .flush({ username: 'ed', is_admin: false, rights: ['youtube_read'] });
    expect(auth.can('youtube_read')).toBe(true);
    expect(auth.can('delete_content')).toBe(false);
  });

  it('forgets the user at the logout', () => {
    auth.login('ed', 'pw').subscribe();
    http
      .expectOne('/api/auth/login/')
      .flush({ username: 'ed', is_admin: false, rights: [] });
    auth.logout().subscribe();
    http.expectOne('/api/auth/logout/').flush(null);
    expect(auth.signedIn()).toBe(false);
  });

  function signIn(): void {
    auth.login('ed', 'pw').subscribe();
    http
      .expectOne('/api/auth/login/')
      .flush({ username: 'ed', is_admin: false, rights: [] });
  }

  it('asks to sign in again, then lets the waiting request go on', () => {
    signIn();
    let resumed = false;
    auth.waitForReauth().subscribe(() => (resumed = true));
    expect(auth.expired()).toBe(true);
    // The page stays: the user is still known, to prefill the dialog.
    expect(auth.user()?.username).toBe('ed');

    signIn();

    expect(resumed).toBe(true);
    expect(auth.expired()).toBe(false);
  });

  it('shares one dialog between the requests that fail together', () => {
    signIn();
    let resumed = 0;
    auth.waitForReauth().subscribe(() => resumed++);
    auth.waitForReauth().subscribe(() => resumed++);

    signIn();

    expect(resumed).toBe(2);
  });

  it('fails the waiting request when the user gives up', () => {
    signIn();
    let failed = false;
    auth.waitForReauth().subscribe({ error: () => (failed = true) });

    auth.abandon();

    expect(failed).toBe(true);
    expect(auth.signedIn()).toBe(false);
    expect(auth.expired()).toBe(false);
  });
});

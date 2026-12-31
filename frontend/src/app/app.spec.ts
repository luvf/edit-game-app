import { provideI18nTesting } from './core/i18n/i18n.testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import {
  HttpTestingController,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { App, queueBadge } from './app';
import { AuthService } from './core/auth/auth.service';

describe('App', () => {
  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [App],
      providers: [
        provideI18nTesting(),
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
      ],
    }).compileComponents();
  });

  it('should create the app', () => {
    const fixture = TestBed.createComponent(App);
    expect(fixture.componentInstance).toBeTruthy();
  });

  it('shows a visitor only the tournaments, and a way to sign in', () => {
    const fixture = TestBed.createComponent(App);
    fixture.detectChanges();
    const page = fixture.nativeElement as HTMLElement;
    expect(
      Array.from(page.querySelectorAll('.app-tab')).map((tab) =>
        tab.textContent?.trim(),
      ),
    ).toEqual(['Tournois']);
    expect(page.querySelector('a[href="/login"]')).toBeTruthy();
    expect(page.querySelector('.user-name')).toBeNull();
  });

  it('shows the main pages as tabs', () => {
    TestBed.inject(AuthService).login('ed', 'pw').subscribe();
    TestBed.inject(HttpTestingController)
      .expectOne('/api/auth/login/')
      .flush({ username: 'ed', is_admin: false, rights: [] });
    const fixture = TestBed.createComponent(App);
    fixture.detectChanges();
    const tabs = (fixture.nativeElement as HTMLElement).querySelectorAll(
      '.app-tab',
    );
    expect(Array.from(tabs).map((tab) => tab.textContent?.trim())).toEqual([
      'Tournois',
      'Games',
      'YouTube',
      'Render queue',
    ]);
  });
});

describe('queueBadge', () => {
  it('counts the jobs in the queue, over those left to do, failures apart', () => {
    expect(
      queueBadge({ WAITING: 3, RUNNING: 1, FAILED: 2, DONE: 80, CREATED: 4 }),
    ).toEqual({ active: 4, pending: 8, failed: 2 });
  });

  it('is empty when no status is there', () => {
    expect(queueBadge({})).toEqual({ active: 0, pending: 0, failed: 0 });
  });
});

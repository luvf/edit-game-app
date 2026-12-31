import { provideI18nTesting } from '../core/i18n/i18n.testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import {
  HttpTestingController,
  provideHttpClientTesting,
} from '@angular/common/http/testing';

import { CreateTournament, suggestedDir } from './create-tournament';

describe('CreateTournament', () => {
  let component: CreateTournament;
  let fixture: ComponentFixture<CreateTournament>;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [CreateTournament],
      providers: [
        provideI18nTesting(),
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
      ],
    }).compileComponents();

    fixture = TestBed.createComponent(CreateTournament);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });

  it('sends the suggested folder when none is given', () => {
    const http = TestBed.inject(HttpTestingController);
    component.form = {
      ...component.form,
      name: 'Jugger Open Paris',
      short_name: '3 jop',
      date: '2027-04-17',
      place: 'Paris',
    };

    component.onCreateTournament();

    const request = http.expectOne(() => true);
    expect(request.request.body.tournament_dir).toBe('2027_04_17_3_jop');
  });

  it('shows what the server refused', () => {
    const http = TestBed.inject(HttpTestingController);
    component.form = {
      ...component.form,
      name: 'a',
      short_name: 'a',
      place: 'b',
    };

    component.onCreateTournament();
    http
      .expectOne(() => true)
      .flush(
        { short_name: ['Ce champ est requis.'] },
        { status: 400, statusText: 'Bad Request' },
      );

    expect(component.error()).toBe('short_name : Ce champ est requis.');
  });
});

describe('suggestedDir', () => {
  it('joins the date and the short name', () => {
    expect(suggestedDir('2026-09-26', ' DM 26/ ')).toBe('2026_09_26_DM_26');
    expect(suggestedDir('2026-09-26', '')).toBe('2026_09_26');
  });
});

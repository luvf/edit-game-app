import { provideI18nTesting } from '../core/i18n/i18n.testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { TournamentEditGamesView } from './tournament-edit-games-view';

describe('TournamentEditGamesView', () => {
  let component: TournamentEditGamesView;
  let fixture: ComponentFixture<TournamentEditGamesView>;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [TournamentEditGamesView],
      providers: [
        provideI18nTesting(),
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
      ],
    }).compileComponents();

    fixture = TestBed.createComponent(TournamentEditGamesView);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });
});

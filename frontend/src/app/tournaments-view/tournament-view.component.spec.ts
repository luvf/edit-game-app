import { provideI18nTesting } from '../core/i18n/i18n.testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';

import { TournamentViewComponent } from './tournament-view.component';

describe('TournamentsView', () => {
  let component: TournamentViewComponent;
  let fixture: ComponentFixture<TournamentViewComponent>;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [TournamentViewComponent],
      providers: [
        provideI18nTesting(),
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
      ],
    }).compileComponents();

    fixture = TestBed.createComponent(TournamentViewComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });

  it('opens the creation form in a dialog', () => {
    expect(component.createVisible()).toBeFalse();
    component.openCreateDialog();
    expect(component.createVisible()).toBeTrue();
  });

  it('puts the rarely used actions of a tournament in its menu', () => {
    component.setMoreItems({ pk: 1, name: 't' } as never);
    expect(component.moreItems.map((item) => item.label)).toEqual([
      'Synchroniser les vidéos',
      'Mettre à jour YouTube',
    ]);
  });
});

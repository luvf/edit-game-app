import { provideI18nTesting } from '../core/i18n/i18n.testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { GameMiniatureComponent, localToIso } from './game-miniature';

describe('GameMiniatureComponent', () => {
  let component: GameMiniatureComponent;
  let fixture: ComponentFixture<GameMiniatureComponent>;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [GameMiniatureComponent],
      providers: [
        provideI18nTesting(),
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
      ],
    }).compileComponents();

    fixture = TestBed.createComponent(GameMiniatureComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });
});

describe('localToIso', () => {
  it('sends the local time typed in the field as the same instant in UTC', () => {
    const typed = '2026-10-03T18:00';
    expect(localToIso(typed)).toBe(new Date(2026, 9, 3, 18, 0).toISOString());
  });

  it('sends nothing for an empty or broken field', () => {
    expect(localToIso('')).toBeUndefined();
    expect(localToIso('pas une date')).toBeUndefined();
  });
});

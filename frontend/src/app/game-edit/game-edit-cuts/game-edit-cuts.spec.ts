import { provideI18nTesting } from '../../core/i18n/i18n.testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { GameEditCutsComponent } from './game-edit-cuts';

describe('GameEditCutsComponent', () => {
  let component: GameEditCutsComponent;
  let fixture: ComponentFixture<GameEditCutsComponent>;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [GameEditCutsComponent],
      providers: [
        provideI18nTesting(),
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
      ],
    }).compileComponents();

    fixture = TestBed.createComponent(GameEditCutsComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });
});

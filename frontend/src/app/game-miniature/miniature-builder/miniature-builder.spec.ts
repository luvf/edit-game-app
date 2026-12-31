import { provideI18nTesting } from '../../core/i18n/i18n.testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { FormControl, FormGroup, FormGroupDirective } from '@angular/forms';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { MiniatureBuilder } from './miniature-builder';

/** The parent form the component reads, as in the page. */
function parentForm(): FormGroupDirective {
  const directive = new FormGroupDirective([], []);
  directive.form = new FormGroup({
    miniatureBuilder: new FormGroup({
      team1: new FormControl(null),
      team2: new FormControl(null),
      viewport: new FormGroup({
        miniature_x_offset: new FormControl(0),
        miniature_y_offset: new FormControl(0),
        miniature_zoom: new FormControl(1),
      }),
    }),
  });
  return directive;
}

describe('MiniatureBuilder', () => {
  let component: MiniatureBuilder;
  let fixture: ComponentFixture<MiniatureBuilder>;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [MiniatureBuilder],
      providers: [
        provideI18nTesting(),
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        { provide: FormGroupDirective, useFactory: parentForm },
      ],
    }).compileComponents();

    fixture = TestBed.createComponent(MiniatureBuilder);
    component = fixture.componentInstance;
    component.formGroupName = 'miniatureBuilder';
    fixture.detectChanges();
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });
});

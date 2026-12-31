import { provideI18nTesting } from '../../core/i18n/i18n.testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { FormControl, FormGroup, FormGroupDirective } from '@angular/forms';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { MetaFieldsComponent } from './meta-fields-components';

/** The parent form the component reads, as in the page. */
function parentForm(): FormGroupDirective {
  const directive = new FormGroupDirective([], []);
  directive.form = new FormGroup({
    meta_fields: new FormGroup({
      video_name: new FormControl(''),
      description: new FormControl(''),
      publication_date: new FormControl(''),
    }),
  });
  return directive;
}

describe('MetaFieldsComponent', () => {
  let component: MetaFieldsComponent;
  let fixture: ComponentFixture<MetaFieldsComponent>;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [MetaFieldsComponent],
      providers: [
        provideI18nTesting(),
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        { provide: FormGroupDirective, useFactory: parentForm },
      ],
    }).compileComponents();

    fixture = TestBed.createComponent(MetaFieldsComponent);
    component = fixture.componentInstance;
    component.formGroupName = 'meta_fields';
    fixture.detectChanges();
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });
});

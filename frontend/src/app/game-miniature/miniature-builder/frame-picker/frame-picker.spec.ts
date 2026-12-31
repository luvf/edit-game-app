import { provideI18nTesting } from '../../../core/i18n/i18n.testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';

import { FramePickerComponent } from './frame-picker';
import { Video, VideoFile } from '../../../core/models/models';

const file = (url: string) => ({ url, format: 'mp4', fps: 60 }) as VideoFile;

const render = (files: Video['files']): Video =>
  ({ pk: 1, duration: 0, owner_type: 'cut', files }) as Video;

describe('FramePickerComponent', () => {
  let fixture: ComponentFixture<FramePickerComponent>;
  let component: FramePickerComponent;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [FramePickerComponent],
      providers: [
        provideI18nTesting(),
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
      ],
    }).compileComponents();

    fixture = TestBed.createComponent(FramePickerComponent);
    component = fixture.componentInstance;
  });

  it('explains that a render is needed when there is none', () => {
    fixture.detectChanges();

    expect(fixture.nativeElement.textContent).toContain(
      'rendu youtube ou high',
    );
    expect(fixture.nativeElement.querySelector('video')).toBeNull();
  });

  it('plays the file the frame is extracted from', () => {
    fixture.componentRef.setInput(
      'video',
      render({
        low: file('/low.mp4'),
        youtube: file('/yt.mp4'),
      }),
    );
    fixture.componentRef.setInput('sourceQuality', 'youtube');
    fixture.detectChanges();

    expect(component.currentUrl()).toBe('/yt.mp4');
  });

  it('falls back to the next file when the browser refuses one', () => {
    fixture.componentRef.setInput(
      'video',
      render({
        high: file('/high.mp4'),
        low: file('/low.mp4'),
      }),
    );
    fixture.componentRef.setInput('sourceQuality', 'high');
    fixture.detectChanges();

    component.onError();
    fixture.detectChanges();

    expect(component.playingQuality()).toBe('low');
    expect(component.unplayable()).toBeFalse();
  });

  it('offers a playable render once every file is refused', () => {
    fixture.componentRef.setInput('video', render({ high: file('/high.mp4') }));
    fixture.componentRef.setInput('sourceQuality', 'high');
    fixture.detectChanges();

    component.onError();
    fixture.detectChanges();

    expect(component.unplayable()).toBeTrue();
    expect(fixture.nativeElement.textContent).toContain(
      'Rendre une version lisible',
    );
  });
});

import { provideI18nTesting } from '../../core/i18n/i18n.testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { CutTimelineComponent } from './cut-timeline';
import { CutCurves } from '../../core/models/models';

/** Curves of 5 steps, 1 s each, as the server returns them. */
function curves(overrides: Partial<CutCurves> = {}): CutCurves {
  return {
    hop: 1,
    duration: 5,
    points: 5,
    steps: 5,
    fps: 60,
    in: [0, 0.25, 1, 0.25, 0],
    out: [0, 0, 0, 0, 1],
    inside: [0.1, 0.9, 0.9, 0.9, 0.1],
    decode: { threshold: { in: 0.5, out: 0.7 } },
    ...overrides,
  };
}

describe('CutTimelineComponent', () => {
  let fixture: ComponentFixture<CutTimelineComponent>;
  let component: CutTimelineComponent;

  beforeEach(async () => {
    // The application runs without zone.js: without this provider, TestBed
    // asks for Zone.js and nothing starts.
    await TestBed.configureTestingModule({
      imports: [CutTimelineComponent],
      providers: [provideI18nTesting(), provideZonelessChangeDetection()],
    }).compileComponents();

    fixture = TestBed.createComponent(CutTimelineComponent);
    component = fixture.componentInstance;
  });

  it('draws nothing without curves', () => {
    fixture.componentRef.setInput('durationFrames', 300);
    fixture.detectChanges();

    expect(component.curveShapes().length).toBe(0);
    expect(fixture.nativeElement.querySelector('.curves')).toBeNull();
  });

  it('draws the three channels when the cut carries them', () => {
    fixture.componentRef.setInput('durationFrames', 300);
    fixture.componentRef.setInput('curves', curves());
    fixture.detectChanges();

    expect(component.curveShapes().map((c) => c.channel)).toEqual([
      'inside',
      'out',
      'in',
    ]);
    expect(fixture.nativeElement.querySelectorAll('.curve').length).toBe(3);
  });

  it('spreads the curves over the real duration, not the whole width', () => {
    // 5 s at 60 fps = 300 frames: the curves cover the bar exactly.
    fixture.componentRef.setInput('durationFrames', 300);
    fixture.componentRef.setInput('curves', curves());
    fixture.detectChanges();
    expect(component.curveSpan()).toBeCloseTo(100, 3);

    // A rush twice as long: the curves stop in the middle, which must show
    // rather than being silently stretched.
    fixture.componentRef.setInput('durationFrames', 600);
    fixture.detectChanges();
    expect(component.curveSpan()).toBeCloseTo(50, 3);
  });

  it('projects a peak at the top of the frame', () => {
    fixture.componentRef.setInput('durationFrames', 300);
    fixture.componentRef.setInput('curves', curves());
    fixture.detectChanges();

    const shape = component.curveShapes().find((c) => c.channel === 'in')!;
    const [x, y] = shape.points.split(' ')[2].split(',').map(Number);

    // The peak is 1 at the 3rd of the 5 steps: in the middle in x, at the top in y.
    expect(x).toBeCloseTo(50, 2);
    expect(y).toBeCloseTo(0, 2);
  });

  it('places the threshold at its height and leaves inside without one', () => {
    fixture.componentRef.setInput('durationFrames', 300);
    fixture.componentRef.setInput('curves', curves());
    fixture.detectChanges();

    const shapes = component.curveShapes();
    expect(shapes.find((c) => c.channel === 'in')!.threshold).toBe(0.5);
    expect(shapes.find((c) => c.channel === 'inside')!.threshold).toBeNull();
    expect(component.thresholdY(0.5)).toBe(50);
  });

  it('draws the preview in its own lane, without touching the edit', () => {
    fixture.componentRef.setInput('durationFrames', 300);
    fixture.componentRef.setInput('points', [{ in: 0, out: 60 }]);
    fixture.componentRef.setInput('previewPoints', [
      { in: 30, out: 90 },
      { in: 150, out: 210 },
    ]);
    fixture.detectChanges();

    expect(component.segments().length).toBe(1);
    expect(component.previewSegments().length).toBe(2);
    expect(component.previewSegments()[0].left).toBeCloseTo(10, 3);
    expect(
      fixture.nativeElement.querySelectorAll('.preview-segment').length,
    ).toBe(2);
    // The recorded edit stays alone in the main bar.
    expect(
      fixture.nativeElement.querySelectorAll('.track .segment').length,
    ).toBe(1);
  });

  it('colours the bands by team, not by side of the field', () => {
    fixture.componentRef.setInput('durationFrames', 1200);
    fixture.componentRef.setInput('points', [
      { in: 0, out: 60, point: 'left' },
      { in: 600, out: 660, point: 'left' },
    ]);
    fixture.componentRef.setInput('events', [
      { type: 'SideSwitch', tc: 300, label: 'côté' },
    ]);
    fixture.detectChanges();

    // Both points are marked left, on either side of the side switch: they
    // are two different teams.
    expect(component.segments().map((s) => s.scorer)).toEqual([
      'team1',
      'team2',
    ]);
    const bands = fixture.nativeElement.querySelectorAll('.track .segment');
    expect(bands[0].classList).toContain('is-team1');
    expect(bands[1].classList).toContain('is-team2');
  });

  it("names the team in a band's tooltip", () => {
    fixture.componentRef.setInput('durationFrames', 1200);
    fixture.componentRef.setInput('points', [
      { in: 0, out: 60, point: 'right' },
    ]);
    fixture.detectChanges();

    expect(component.segments()[0].title).toContain('équipe 2');
  });

  it('a point without a side carries no team', () => {
    fixture.componentRef.setInput('durationFrames', 1200);
    fixture.componentRef.setInput('points', [{ in: 0, out: 60 }]);
    fixture.detectChanges();

    expect(component.segments()[0].scorer).toBe('nopoint');
  });

  it('shows no preview lane by default', () => {
    fixture.componentRef.setInput('durationFrames', 300);
    fixture.componentRef.setInput('points', [{ in: 0, out: 60 }]);
    fixture.detectChanges();

    expect(fixture.nativeElement.querySelector('.preview-track')).toBeNull();
  });

  it('lays the review markers and takes the player there on click', () => {
    const seeked: number[] = [];
    fixture.componentRef.setInput('durationFrames', 300);
    fixture.componentRef.setInput('reviewMarkers', [
      {
        frame: 150,
        kind: 'in_incertain',
        detail: 'score 0.52',
        source: 'review',
      },
      {
        frame: 240,
        kind: 'out_orphelin',
        detail: 'out sans in ouvert',
        source: 'rejected',
      },
    ]);
    fixture.detectChanges();
    component.seek.subscribe((frame) => seeked.push(frame));

    const ticks: HTMLElement[] = Array.from(
      fixture.nativeElement.querySelectorAll('.review-tick'),
    );
    expect(ticks.length).toBe(2);
    expect(component.reviewTicks()[0].left).toBeCloseTo(50, 3);
    expect(ticks[1].classList).toContain('is-rejected');

    ticks[1].dispatchEvent(new PointerEvent('pointerdown', { bubbles: true }));
    // The marker's exact frame, not the pointer's position.
    expect(seeked).toEqual([240]);
  });

  it('ignores a marker falling outside the rush', () => {
    fixture.componentRef.setInput('durationFrames', 300);
    fixture.componentRef.setInput('reviewMarkers', [
      {
        frame: 900,
        kind: 'pause_longue',
        detail: 'hors champ',
        source: 'review',
      },
    ]);
    fixture.detectChanges();

    expect(component.reviewTicks().length).toBe(0);
  });

  it('reads the three probabilities under the cursor', () => {
    fixture.componentRef.setInput('durationFrames', 300);
    fixture.componentRef.setInput('curves', curves());
    fixture.detectChanges();

    component.hoverFrame.set(150);
    expect(component.hoverValues()).toBe('in 1.00 · out 0.00 · dans 0.90');
  });

  it('reads nothing beyond the end of the curves', () => {
    fixture.componentRef.setInput('durationFrames', 600);
    fixture.componentRef.setInput('curves', curves());
    fixture.detectChanges();

    component.hoverFrame.set(590);
    expect(component.hoverValues()).toBe('');
  });
});

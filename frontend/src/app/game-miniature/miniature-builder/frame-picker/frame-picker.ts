import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  ElementRef,
  inject,
  input,
  output,
  signal,
  viewChild,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ButtonModule } from 'primeng/button';
import { SliderModule } from 'primeng/slider';
import { switchMap } from 'rxjs';
import { TmpImage, Video, VideoQuality } from '../../../core/models/models';
import {
  CutsService,
  TmpImageService,
} from '../../../core/services/misc-hateoas-models.service';
import { FALLBACK_FPS } from '../../../game-edit/video-player/video-player';
import {
  cropRect,
  FRAME_HEIGHT,
  FRAME_WIDTH,
  formatPosition,
  offsetsFromTopLeft,
  playbackOrder,
  zoomAround,
} from './frame-picker.logic';
import { TranslocoPipe } from '@jsverse/transloco';
import { I18nService } from '../../../core/i18n/i18n.service';

/**
 * Choosing a thumbnail's picture in the published video.
 *
 * The render is read here as in a player: the picture is searched to the
 * frame, and the framing is drawn over it, with the mouse (drag, wheel). The
 * position goes up in seconds: the back extracts the picture at the same
 * instant, from the `sourceQuality` file of the same render.
 */
@Component({
  selector: 'app-frame-picker',
  standalone: true,
  imports: [TranslocoPipe, FormsModule, ButtonModule, SliderModule],
  templateUrl: './frame-picker.html',
  styleUrl: './frame-picker.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class FramePickerComponent {
  /** The published render, with its files by quality. */
  readonly video = input<Video | null>(null);
  /** The quality the back extracts the picture from. */
  readonly sourceQuality = input<string | null>(null);
  /** Recorded position, in seconds; null for an old metadata. */
  readonly seconds = input<number | null>(null);
  /** Old position, as a fraction of the duration, when `seconds` is missing. */
  readonly fraction = input(0);
  readonly xOffset = input(0);
  readonly yOffset = input(0);
  readonly zoom = input(1);
  readonly miniatureUrl = input<string | null>(null);

  readonly secondsChange = output<number>();
  readonly xOffsetChange = output<number>();
  readonly yOffsetChange = output<number>();
  readonly zoomChange = output<number>();

  private readonly videoElement =
    viewChild<ElementRef<HTMLVideoElement>>('videoElement');
  private readonly overlay =
    viewChild<ElementRef<HTMLCanvasElement>>('overlay');

  private readonly i18n = inject(I18nService);
  private readonly cutsService = inject(CutsService);
  private readonly tmpImageService = inject(TmpImageService);

  /** Fichiers a essayer, le fichier extrait en tete. */
  readonly candidates = computed(() => {
    const video = this.video();
    return video ? playbackOrder(video.files, this.sourceQuality()) : [];
  });
  private readonly candidateIndex = signal(0);
  readonly playingQuality = computed<VideoQuality | null>(
    () => this.candidates()[this.candidateIndex()] ?? null,
  );
  readonly currentUrl = computed(() => {
    const quality = this.playingQuality();
    return quality ? (this.video()?.files[quality]?.url ?? null) : null;
  });
  /** No file of the render can be played by this browser. */
  readonly unplayable = computed(
    () => this.candidates().length > 0 && this.playingQuality() === null,
  );

  readonly duration = signal(0);
  readonly position = signal(0);
  readonly playing = signal(false);
  readonly fps = computed(() => {
    const quality = this.playingQuality();
    return (quality && this.video()?.files[quality]?.fps) || FALLBACK_FPS;
  });
  readonly positionLabel = computed(() =>
    formatPosition(this.position(), this.fps()),
  );
  readonly durationLabel = computed(() =>
    formatPosition(this.duration(), this.fps()),
  );

  readonly miniature = signal<TmpImage | null>(null);
  /** The picture changes under the same URL at each generation: it is reloaded. */
  readonly miniatureSrc = computed(() => {
    const image = this.miniature()?.image;
    return image ? `${image}?t=${Date.now()}` : null;
  });
  readonly renderStatus = signal<string | null>(null);

  /** Position a reprendre apres un changement de fichier, en secondes. */
  private pendingSeek: number | null = null;
  private placed = false;
  private drag: { dx: number; dy: number } | null = null;

  constructor() {
    // Another render: start again from the first file and the recorded position.
    effect(() => {
      this.video();
      this.candidateIndex.set(0);
      this.placed = false;
      this.pendingSeek = null;
    });
    effect(() => this.drawOverlay());
    effect(() => {
      const url = this.miniatureUrl();
      if (!url) {
        this.miniature.set(null);
        return;
      }
      this.tmpImageService.get(url).subscribe({
        next: (image) => this.miniature.set(image),
        error: () => this.miniature.set(null),
      });
    });
  }

  onLoadedMetadata(): void {
    const element = this.videoElement()?.nativeElement;
    if (!element) return;
    this.duration.set(Number.isFinite(element.duration) ? element.duration : 0);
    let target = this.pendingSeek;
    if (target === null && !this.placed) {
      target = this.seconds() ?? this.fraction() * this.duration();
    }
    this.pendingSeek = null;
    this.placed = true;
    if (target !== null) this.seekTo(target);
  }

  /** The browser refuses this file (codec): move to the next. */
  onError(): void {
    const element = this.videoElement()?.nativeElement;
    if (element && this.placed) this.pendingSeek = element.currentTime;
    this.candidateIndex.update((index) => index + 1);
  }

  onTimeUpdate(): void {
    const element = this.videoElement()?.nativeElement;
    if (!element) return;
    this.position.set(element.currentTime);
    if (element.paused) this.secondsChange.emit(element.currentTime);
  }

  onPlayState(): void {
    const element = this.videoElement()?.nativeElement;
    if (!element) return;
    this.playing.set(!element.paused && !element.ended);
    if (element.paused) this.secondsChange.emit(element.currentTime);
  }

  togglePlay(): void {
    const element = this.videoElement()?.nativeElement;
    if (!element) return;
    if (element.paused) void element.play().catch(() => {});
    else element.pause();
  }

  /** Moves forward or back by a number of frames, playback paused. */
  stepFrames(frames: number): void {
    const element = this.videoElement()?.nativeElement;
    if (!element) return;
    element.pause();
    this.seekTo(element.currentTime + frames / this.fps());
  }

  stepSeconds(seconds: number): void {
    const element = this.videoElement()?.nativeElement;
    if (!element) return;
    element.pause();
    this.seekTo(element.currentTime + seconds);
  }

  seekTo(seconds: number): void {
    const element = this.videoElement()?.nativeElement;
    if (!element) return;
    const end = this.duration() || seconds;
    element.currentTime = Math.min(Math.max(0, seconds), end);
    this.position.set(element.currentTime);
    if (element.paused) this.secondsChange.emit(element.currentTime);
  }

  onKeydown(event: KeyboardEvent): void {
    const step = event.shiftKey ? 'seconds' : 'frames';
    if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') {
      const direction = event.key === 'ArrowRight' ? 1 : -1;
      if (step === 'seconds') this.stepSeconds(direction);
      else this.stepFrames(direction);
    } else if (event.key === ' ') {
      this.togglePlay();
    } else {
      return;
    }
    event.preventDefault();
  }

  /** Asks for a `low` (H.264) render of the same cut, playable everywhere. */
  requestPlayableRender(): void {
    const cutHref = this.video()?._links?.cut?.href;
    if (!cutHref) return;
    this.renderStatus.set(this.i18n.t('framePicker.adding'));
    this.cutsService
      .get(cutHref)
      .pipe(
        switchMap((cut) =>
          this.cutsService.render_cut(cut, { preset: 'low', to_queue: true }),
        ),
      )
      .subscribe({
        next: () => this.renderStatus.set(this.i18n.t('framePicker.added')),
        error: () =>
          this.renderStatus.set(this.i18n.t('framePicker.addFailed')),
      });
  }

  // Framing, drawn on a canvas laid over the video.

  onPointerDown(event: MouseEvent): void {
    const point = this.pointFromEvent(event);
    if (!point) return;
    const rect = cropRect(this.xOffset(), this.yOffset(), this.zoom());
    const inside =
      point.x >= rect.x &&
      point.x <= rect.x + rect.w &&
      point.y >= rect.y &&
      point.y <= rect.y + rect.h;
    if (!inside) return;
    this.drag = { dx: point.x - rect.x, dy: point.y - rect.y };
    (event.currentTarget as HTMLElement).style.cursor = 'grabbing';
  }

  onPointerMove(event: MouseEvent): void {
    const point = this.pointFromEvent(event);
    if (!point) return;
    const target = event.currentTarget as HTMLElement;
    if (!this.drag) {
      const rect = cropRect(this.xOffset(), this.yOffset(), this.zoom());
      const over =
        point.x >= rect.x &&
        point.x <= rect.x + rect.w &&
        point.y >= rect.y &&
        point.y <= rect.y + rect.h;
      target.style.cursor = over ? 'grab' : 'default';
      return;
    }
    const offsets = offsetsFromTopLeft(
      point.x - this.drag.dx,
      point.y - this.drag.dy,
      this.zoom(),
    );
    this.xOffsetChange.emit(offsets.xOffset);
    this.yOffsetChange.emit(offsets.yOffset);
  }

  onPointerUp(event: MouseEvent): void {
    this.drag = null;
    (event.currentTarget as HTMLElement).style.cursor = 'default';
  }

  onWheel(event: WheelEvent): void {
    const point = this.pointFromEvent(event);
    if (!point) return;
    event.preventDefault();
    const next = zoomAround(
      { xOffset: this.xOffset(), yOffset: this.yOffset(), zoom: this.zoom() },
      event.deltaY < 0 ? 1.1 : 1 / 1.1,
      point.x,
      point.y,
    );
    this.zoomChange.emit(next.zoom);
    this.xOffsetChange.emit(next.xOffset);
    this.yOffsetChange.emit(next.yOffset);
  }

  /** Coordonnees d'un evenement dans l'espace de l'image (1920 x 1080). */
  private pointFromEvent(event: MouseEvent): { x: number; y: number } | null {
    const canvas = this.overlay()?.nativeElement;
    if (!canvas) return null;
    const box = canvas.getBoundingClientRect();
    if (!box.width || !box.height) return null;
    return {
      x: ((event.clientX - box.left) / box.width) * FRAME_WIDTH,
      y: ((event.clientY - box.top) / box.height) * FRAME_HEIGHT,
    };
  }

  /** Darkens what falls outside the framing and draws the rectangle. */
  private drawOverlay(): void {
    const canvas = this.overlay()?.nativeElement;
    const rect = cropRect(this.xOffset(), this.yOffset(), this.zoom());
    const context = canvas?.getContext('2d');
    if (!canvas || !context) return;
    canvas.width = FRAME_WIDTH;
    canvas.height = FRAME_HEIGHT;
    context.clearRect(0, 0, FRAME_WIDTH, FRAME_HEIGHT);
    context.fillStyle = 'rgba(0, 0, 0, 0.45)';
    context.fillRect(0, 0, FRAME_WIDTH, FRAME_HEIGHT);
    context.clearRect(rect.x, rect.y, rect.w, rect.h);
    context.strokeStyle = '#ffffff';
    context.lineWidth = 4;
    context.strokeRect(rect.x, rect.y, rect.w, rect.h);
  }
}

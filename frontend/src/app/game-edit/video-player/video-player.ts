import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  EventEmitter,
  Input,
  input,
  OnChanges,
  Output,
  signal,
  SimpleChanges,
  ViewChild,
} from '@angular/core';
import {
  Video,
  VideoFile,
  VideoFiles,
  VideoQuality,
} from '../../core/models/models';
import { FormsModule } from '@angular/forms';
import { ButtonModule } from 'primeng/button';
import { SelectModule } from 'primeng/select';
import { HttpClient } from '@angular/common/http';
import { TranslocoPipe } from '@jsverse/transloco';

/**
 * Only used when the API returns no fps: a file never probed, missing from
 * the disk, or unreadable. The rushes are in 60000/1001.
 */
export const FALLBACK_FPS = 60000 / 1001;
@Component({
  selector: 'app-video-player',
  imports: [TranslocoPipe, FormsModule, ButtonModule, SelectModule],
  templateUrl: './video-player.html',
  styleUrl: './video-player.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class VideoPlayer implements OnChanges {
  @ViewChild('videoElement') videoElement?: ElementRef<HTMLVideoElement>;

  @Input() sourceVideo!: Video;
  /**
   * Largest height of the picture. The rush deserves the screen, the
   * rendered cut that follows it in the column must stay a preview.
   */
  readonly maxHeight = input('62vh');
  /**
   * What the browser downloads before playback starts. The rush deserves
   * `auto`: one jumps into it at once. A secondary preview stays on
   * `metadata`, otherwise two downloads compete for the connections of the
   * media server, which may be the NAS.
   */
  readonly preload = input<'auto' | 'metadata' | 'none'>('auto');

  readonly currentFrame = signal(0);
  @Output() currentFrameChange = new EventEmitter<number>();
  /** Real frame rate of the source shown, once the quality is chosen. */
  @Output() fpsChange = new EventEmitter<number>();
  /** Duration of the source in frames, only known once the metadata is read. */
  @Output() durationFramesChange = new EventEmitter<number>();
  availableQualities = signal<VideoQuality[]>([]);
  selectedQuality = signal<VideoQuality | null>(null);
  currentVideoUrl = signal<string | null>(null);
  readonly currentTimecode = signal('00:00:00');
  private fps = FALLBACK_FPS;

  private pendingSeekTime: number | null = null;
  private pendingPlayAfterLoad = false;
  private isApplyingQuality = false;

  constructor(private http: HttpClient) {}

  ngOnChanges(changes: SimpleChanges) {
    if (changes['sourceVideo']) {
      this.initQualities();
    }
  }

  onTimeUpdate() {
    const video = this.videoElement?.nativeElement;
    if (!video) return;

    const timeSeconds = video.currentTime;
    const frame = this.timeToFrame(timeSeconds);
    if (frame === this.currentFrame()) return;

    this.currentFrame.set(frame);
    this.currentTimecode.set(this.formatTimecode(timeSeconds, this.fps));
    this.currentFrameChange.emit(frame);
  }

  onLoadedMetadata() {
    const video = this.videoElement?.nativeElement;
    if (!video) return;

    // The new source is ready: seeking is possible again.
    this.isApplyingQuality = false;

    if (Number.isFinite(video.duration)) {
      this.durationFramesChange.emit(this.timeToFrame(video.duration));
    }

    if (this.pendingSeekTime !== null) {
      const target = Math.max(
        0,
        Math.min(
          Number.isFinite(video.duration)
            ? video.duration
            : this.pendingSeekTime,
          this.pendingSeekTime,
        ),
      );
      video.currentTime = target;
      this.pendingSeekTime = null;
    }
  }

  onCanPlay() {
    const video = this.videoElement?.nativeElement;
    if (!video) return;

    // Safety net in case loadedmetadata did not fire.
    this.isApplyingQuality = false;

    if (this.pendingPlayAfterLoad) {
      this.pendingPlayAfterLoad = false;
      void video.play().catch(() => {});
    }
  }

  setQuality(q: VideoQuality) {
    if (!this.sourceVideo) return;
    const nextUrl = this.sourceVideo.files[q] ?? null;
    if (!nextUrl) return;
    if (this.selectedQuality() === q) return;

    const video = this.videoElement?.nativeElement;
    const wasPlaying = !!video && !video.paused && !video.ended;
    const currentTime = video?.currentTime ?? 0;

    this.applySource(q, nextUrl);

    this.isApplyingQuality = true;
    this.pendingSeekTime = currentTime;
    this.pendingPlayAfterLoad = wasPlaying;
  }

  /** Sets playback on a given frame (called by the parent). */
  goToFrame(frame: number): void {
    const video = this.videoElement?.nativeElement;
    if (!video) return;

    const targetSeconds = Math.max(0, frame / this.fps);

    // Source being reloaded: the seek is applied on loadedmetadata.
    if (this.isApplyingQuality) {
      this.pendingSeekTime = targetSeconds;
      return;
    }

    video.currentTime = Number.isFinite(video.duration)
      ? Math.min(video.duration, targetSeconds)
      : targetSeconds;
  }

  seekBy(steps: number): void {
    const video = this.videoElement?.nativeElement;
    if (!video) return;
    const offsetSeconds = steps * 1.5;
    const targetTime = Math.max(0, video.currentTime + offsetSeconds);
    video.currentTime = Number.isFinite(video.duration)
      ? Math.min(video.duration, targetTime)
      : targetTime;
  }

  // Utilitaires
  frameToTime(frame: number): number {
    return frame / this.fps;
  }

  timeToFrame(time: number): number {
    return Math.round(time * this.fps);
  }

  private initQualities(): void {
    if (!this.sourceVideo?.files) return;
    const sourceVideoFiles: VideoFiles = this.sourceVideo.files;
    const available = Object.keys(sourceVideoFiles) as VideoQuality[];
    this.availableQualities.set(available);
    // The archive is the heaviest source: it is only chosen if the proxy
    // exposes none of its qualities. A quality unknown to this order (the
    // av1 variants) stays playable as a last resort.
    const order: VideoQuality[] = ['low', 'medium', 'high', 'archive'];
    const quality =
      order.find((item) => available.includes(item)) ?? available[0];
    const file = quality ? sourceVideoFiles[quality] : undefined;
    if (!quality || !file) return;

    const video = this.videoElement?.nativeElement;
    const currentTime = video?.currentTime ?? 0;
    const wasPlaying = !!video && !video.paused && !video.ended;
    const previousUrl = this.currentVideoUrl();

    this.applySource(quality, file);

    // The file does not change (new list of qualities on the same source):
    // nothing to reload, so no pending seek to arm.
    if (this.currentVideoUrl() === previousUrl) return;

    if (currentTime > 0) {
      this.isApplyingQuality = true;
      this.pendingSeekTime = currentTime;
      this.pendingPlayAfterLoad = wasPlaying;
    }
  }

  /** Selects a file and adopts its real frame rate. */
  private applySource(quality: VideoQuality, file: VideoFile): void {
    this.selectedQuality.set(quality);
    this.currentVideoUrl.set(file.url);
    this.fps = file.fps ?? FALLBACK_FPS;
    this.fpsChange.emit(this.fps);
  }

  private formatTimecode(timeSeconds: number, fps: number): string {
    if (!Number.isFinite(timeSeconds) || timeSeconds < 0) return '00:00:00';
    // The frame counter is expressed in nominal fps (60 for 59.94),
    // otherwise the modulo returns a fraction.
    const nominalFps = Math.max(1, Math.round(fps));
    const totalFrames = Math.floor(timeSeconds * fps);
    const minutes = Math.floor(totalFrames / nominalFps / 60);
    const seconds = Math.floor(totalFrames / nominalFps) % 60;
    const frames = totalFrames % nominalFps;
    return `${minutes.toString().padStart(2, '0')}:${seconds
      .toString()
      .padStart(2, '0')}:${frames.toString().padStart(2, '0')}`;
  }
}

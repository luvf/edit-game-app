// Angular
import {
  Component,
  EventEmitter,
  inject,
  Input,
  OnInit,
  Output,
} from '@angular/core';
import { CommonModule } from '@angular/common';
import { SelectModule } from 'primeng/select';
import { InputTextModule } from 'primeng/inputtext';
import { TextareaModule } from 'primeng/textarea';
import { ButtonModule } from 'primeng/button';
import {
  FormsModule,
  FormGroup,
  FormGroupDirective,
  ReactiveFormsModule,
} from '@angular/forms';
import { YtVideoSummary } from '../../core/models/models';
import { ytStatus } from '../../core/yt-status';
import { TranslocoPipe } from '@jsverse/transloco';
import { AppDatePipe } from '../../core/i18n/locale.pipes';

/** A YouTube video to add, in the « Add a YouTube video » menu. */
export interface YtVideoChoice {
  label: string;
  value: number;
}

@Component({
  selector: 'app-meta-fields',
  standalone: true,
  imports: [
    CommonModule,
    TranslocoPipe,
    AppDatePipe,
    SelectModule,
    InputTextModule,
    TextareaModule,
    ButtonModule,
    FormsModule,
    ReactiveFormsModule,
  ],
  templateUrl: `meta-fields-components.html`,
  styleUrl: 'meta-fields-components.css',
})
export class MetaFieldsComponent implements OnInit {
  @Input() formGroupName!: string;
  /** The YouTube videos linked to the thumbnail, newest first. */
  @Input() linkedVideos: YtVideoSummary[] = [];
  /** pk of the video the publication updates. */
  @Input() targetPk: number | null = null;
  /** The channel's videos that can also be linked. */
  @Input() addChoices: YtVideoChoice[] = [];
  @Output() targetChosen = new EventEmitter<number>();
  @Output() videoUnlinked = new EventEmitter<number>();
  @Output() videoAdded = new EventEmitter<number>();
  form!: FormGroup;

  private gameFormGroup: FormGroupDirective = inject(FormGroupDirective);

  ngOnInit(): void {
    this.form = this.gameFormGroup.control.get(this.formGroupName) as FormGroup;
  }

  statusOf(video: YtVideoSummary) {
    return ytStatus(video);
  }

  youtubeUrl(video: YtVideoSummary): string {
    return `https://www.youtube.com/watch?v=${video.video_id}`;
  }

  setPublicationToNow(): void {
    const date = new Date(Date.now() + 5 * 60 * 1000);
    this.form.patchValue({ publication_date: this.toDatetimeLocal(date) });
  }

  private toDatetimeLocal(date: Date): string {
    const pad = (n: number) => n.toString().padStart(2, '0');
    const yyyy = date.getFullYear();
    const mm = pad(date.getMonth() + 1);
    const dd = pad(date.getDate());
    const hh = pad(date.getHours());
    const mi = pad(date.getMinutes());
    return `${yyyy}-${mm}-${dd}T${hh}:${mi}`;
  }
}

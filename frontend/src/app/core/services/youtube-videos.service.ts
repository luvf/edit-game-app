import { API_URL } from '../api-url';
import { inject, Injectable } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable } from 'rxjs';

/** A video of the channel, as the YouTube page lists it. */
export interface YtVideoRow {
  pk: number;
  video_id: string;
  title: string;
  privacy_status: string;
  scheduled: boolean;
  publication_date: string;
  /** Duration in seconds, null until the channel was read again. */
  duration: number | null;
  /** A short: vertical and 3 minutes at most, or tagged #shorts. */
  is_short: boolean;
  /** The last read of the channel no longer found it on YouTube. */
  missing: boolean;
  /** pk and name of its channel. */
  channel: number;
  channel_name: string;
  /** pk of the linked VideoMetadata, or null. */
  linked_video: number | null;
  /** The video name (or the name) of the linked VideoMetadata. */
  linked_name: string | null;
  linked_tournament: string | null;
  /** How many videos are linked to its VideoMetadata: 2 and more, duplicate. */
  shared: number;
  /** The publication of its VideoMetadata goes to this one. */
  is_target: boolean;
  /** pk of the free VideoMetadata whose video name is this title. */
  suggestion: number | null;
}

/** Une chaine YouTube. */
export interface YtChannel {
  pk: number;
  name: string;
  is_default: boolean;
  videos: number;
  /** What reading it again costs in quota, estimated. */
  refresh_units: number;
}

/** The day's YouTube quota, counted here: shared by all channels. */
export interface YtQuota {
  used: number;
  limit: number;
  resets_at: string;
  costs: {
    refresh: number;
    upload_description: number;
    upload_miniature: number;
  };
}

/** A VideoMetadata to link a video to. */
export interface LinkChoice {
  pk: number;
  name: string;
  video_name: string;
  tournament: string;
}

/** The videos of the YouTube channel, and their link to the VideoMetadata. */
@Injectable({ providedIn: 'root' })
export class YoutubeVideosService {
  private readonly http = inject(HttpClient);
  private readonly baseUrl = `${API_URL}yt_videos/`;

  /**
   * The address Google signs the channel's owner in at: the browser goes
   * there, Google brings it back to `next`, a page of this app.
   */
  authorize(channel: number, next: string): Observable<{ url: string }> {
    return this.http.get<{ url: string }>(`${API_URL}youtube/authorize/`, {
      params: { channel, next },
    });
  }

  overview(): Observable<YtVideoRow[]> {
    return this.http.get<YtVideoRow[]>(`${this.baseUrl}overview/`);
  }

  linkChoices(): Observable<LinkChoice[]> {
    return this.http.get<LinkChoice[]>(`${this.baseUrl}link_choices/`);
  }

  /** Links the video to a VideoMetadata; null detaches it. */
  link(
    video: YtVideoRow,
    metadataPk: number | null,
  ): Observable<{ pk: number; linked_video: number | null }> {
    return this.http.post<{ pk: number; linked_video: number | null }>(
      `${this.baseUrl}${video.pk}/link/`,
      { video_metadata: metadataPk },
    );
  }

  /** Reads the channels on YouTube again: titles, states, schedules. */
  refresh(): Observable<{ status: string; count: number }> {
    return this.http.post<{ status: string; count: number }>(
      `${this.baseUrl}refresh/`,
      {},
    );
  }

  channels(): Observable<YtChannel[]> {
    return this.http.get<YtChannel[]>(`${this.baseUrl}channels/`);
  }

  quota(): Observable<YtQuota> {
    return this.http.get<YtQuota>(`${this.baseUrl}quota/`);
  }

  /** Detaches a video from its VideoMetadata. */
  unlink(videoPk: number): Observable<unknown> {
    return this.http.post(`${this.baseUrl}${videoPk}/link/`, {
      video_metadata: null,
    });
  }

  /** Forgets the video here: YouTube keeps it. */
  remove(videoPk: number): Observable<unknown> {
    return this.http.delete(`${this.baseUrl}${videoPk}/`);
  }

  /** Links a video, besides those already linked. */
  linkTo(videoPk: number, metadataPk: number): Observable<unknown> {
    return this.http.post(`${this.baseUrl}${videoPk}/link/`, {
      video_metadata: metadataPk,
    });
  }

  /** Chooses the video the publication of a VideoMetadata updates. */
  setTarget(metadataPk: number, videoPk: number | null): Observable<unknown> {
    return this.http.post(`${this.metadataUrl(metadataPk)}set-yt-target/`, {
      yt_video: videoPk,
    });
  }

  /** The address of a VideoMetadata, as the thumbnail page expects it. */
  metadataUrl(pk: number): string {
    return `${API_URL}video_metadatas/${pk}/`;
  }
}

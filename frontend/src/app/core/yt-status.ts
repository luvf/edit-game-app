import { Yt_Video } from './models/models';

/** The state of a video on YouTube, as the column shows it. */
export interface YtStatus {
  /** Translation key of the state. */
  label: string;
  /** The scheduled publication date, for a scheduled video. */
  date: Date | null;
  /** The scheduled date has passed: YouTube has probably published it since. */
  overdue: boolean;
  /** YouTube no longer has it: deleted, or invisible for this account. */
  missing?: boolean;
}

/**
 * The state of a YouTube video: public, unlisted, scheduled, private, or
 * missing when the last read of the channel no longer found it.
 */
export function ytStatus(
  video: Pick<Yt_Video, 'privacy_status' | 'publication_date' | 'scheduled'> & {
    missing?: boolean;
  },
  now = Date.now(),
): YtStatus {
  if (video.missing) {
    return {
      label: 'yt.status.missing',
      date: null,
      overdue: false,
      missing: true,
    };
  }
  if (video.privacy_status === 'public') {
    return { label: 'yt.status.public', date: null, overdue: false };
  }
  if (video.privacy_status === 'unlisted') {
    return { label: 'yt.status.unlisted', date: null, overdue: false };
  }
  if (video.scheduled) {
    const date = new Date(video.publication_date);
    return {
      label: 'yt.status.scheduled',
      date,
      overdue: date.getTime() <= now,
    };
  }
  return { label: 'yt.status.private', date: null, overdue: false };
}

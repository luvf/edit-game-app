import { Injectable, signal } from '@angular/core';
import { CardTake } from '../core/services/card.service';
import { isCameraVideo, lrvName } from './card-plan';
import { readMp4Info } from './mp4-index';

/** A chapter of a take, as it is on the PC: the video and its `.LRV`. */
export interface LocalChapter {
  video: File;
  lrv: File | null;
  /** Its duration, read in its index; null if the index does not give it. */
  duration: number | null;
}

/**
 * The original name of a card's file, as the server keeps it:
 * `card/GX011167.MP4` or, renamed, `card/card_GX011167.MP4`.
 */
export function localName(serverName: string, folder: string): string {
  const name = serverName.split('/').pop() ?? serverName;
  const prefix = `${folder}_`;
  return folder && name.startsWith(prefix) ? name.slice(prefix.length) : name;
}

/**
 * The files of a card chosen on the PC, kept while the tab lives: the
 * validation page reads the videos there, not on the server. A browser does
 * not keep access to files after a reload: the card's folder must then be
 * chosen again.
 */
@Injectable({ providedIn: 'root' })
export class CardFilesService {
  /** Par carte, les fichiers par nom en majuscules. */
  private readonly cards = new Map<number, Map<string, File>>();

  /** Changes with each card kept: whatever reads the files follows. */
  readonly version = signal(0);

  /** Keeps the files of a card, videos and `.LRV`. */
  keep(card: number, files: File[]): void {
    this.cards.set(
      card,
      new Map(files.map((file) => [file.name.toUpperCase(), file])),
    );
    this.version.update((v) => v + 1);
  }

  has(card: number): boolean {
    return this.cards.has(card);
  }

  /** The PC file of a card's file, by its name on the server. */
  file(card: number, folder: string, serverName: string): File | null {
    this.version();
    return (
      this.cards.get(card)?.get(localName(serverName, folder).toUpperCase()) ??
      null
    );
  }

  /**
   * The chapters of a take on the PC, in order; null when one is missing
   * (card not chosen, or another card).
   */
  async chapters(
    card: number,
    folder: string,
    take: CardTake,
  ): Promise<LocalChapter[] | null> {
    const files = this.cards.get(card);
    if (!files) return null;
    const chapters: LocalChapter[] = [];
    for (const name of take.files) {
      const original = localName(name, folder).toUpperCase();
      const video = files.get(original);
      if (!video || !isCameraVideo(video.name)) return null;
      const info = await readMp4Info(video);
      chapters.push({
        video,
        lrv: files.get(lrvName(original)) ?? null,
        duration: info.duration,
      });
    }
    return chapters;
  }
}

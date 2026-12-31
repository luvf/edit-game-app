import { CanDirective } from '../core/auth/can.directive';
import { AuthService } from '../core/auth/auth.service';
import { Component, computed, inject, OnInit, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { Tournament, TournamentStorage } from '../core/models/models';
import { TournamentService } from '../core/services/tournament.service';
import { TableModule } from 'primeng/table';
import { ButtonModule } from 'primeng/button';
import { MenuModule } from 'primeng/menu';
import { DialogModule } from 'primeng/dialog';
import { MenuItem } from 'primeng/api';
import { PaginatedResult } from '../core/hateoas.service';
import { FormsModule } from '@angular/forms';
import { CreateTournament } from '../create-tournament/create-tournament';
import {
  GameDiskComponent,
  TOURNAMENT_DISK_TITLE,
  totalBytes,
} from '../game-files/game-files';
import { RouterLink } from '@angular/router';
import { RowLinkDirective } from '../core/row-link.directive';
import { TranslocoPipe } from '@jsverse/transloco';
import { I18nService } from '../core/i18n/i18n.service';

/**
 * Container view that lists tournaments and provides actions per tournament.
 *
 * Responsibilities:
 * - Load tournaments from the API (HATEOAS collection).
 * - Display counts of related games per tournament.
 * - Trigger domain actions such as syncing videos or updating YouTube data.
 * - Navigate to the tournament games view.
 */

@Component({
  selector: 'app-tournaments_view',
  templateUrl: './tournament-view.component.html',
  standalone: true,
  imports: [
    CanDirective,
    TranslocoPipe,
    RowLinkDirective,
    RouterLink,
    CommonModule,
    FormsModule,
    TableModule,
    ButtonModule,
    MenuModule,
    DialogModule,
    CreateTournament,
    GameDiskComponent,
  ],

  styleUrl: './tournament-view.component.css',
})
export class TournamentViewComponent implements OnInit {
  tournaments = signal<Tournament[]>([]);
  /** The disk space of each tournament, loaded after the list. */
  storage = signal<Record<string, TournamentStorage>>({});
  protected readonly diskTitle = TOURNAMENT_DISK_TITLE;
  private readonly i18n = inject(I18nService);
  /** A visitor without an account sees the list, not the disk space or the files. */
  protected readonly auth = inject(AuthService);
  total = signal(0);
  /** The tournaments, with what the table sorts: the disk space. */
  readonly rows = computed(() =>
    this.tournaments().map((tournament) => ({
      ...tournament,
      diskBytes: totalBytes(this.storage()[tournament.pk]),
      dateTime: tournament.date ? new Date(tournament.date).getTime() : 0,
      year: tournament.date ? tournament.date.slice(0, 4) : '',
    })),
  );
  /** The sort column: sorted by date, the list is split by year. */
  readonly sortField = signal('dateTime');
  readonly byYear = computed(() => this.sortField() === 'dateTime');

  /** Does the tournament at this place, in table order, open its year? */
  opensYear(sorted: { year: string }[], index: number): boolean {
    return index === 0 || sorted[index - 1]?.year !== sorted[index]?.year;
  }
  readonly createVisible = signal(false);
  /** A row's « ⋯ » menu, filled for the clicked tournament. */
  moreItems: MenuItem[] = [];

  private tournamentService = inject(TournamentService);
  private loadingMore = false;
  private pageSize = 20;

  /**
   * Initializes the component by loading the tournaments list.
   *
   * Note: HateoasService.list returns Observable<Tournament[]> based on the provided implementation.
   */
  ngOnInit(): void {
    this.loadFirstPage();
    this.loadStorage();
  }

  /** The space of each tournament: a few seconds, the server walks the folders. */
  private loadStorage(): void {
    if (!this.auth.signedIn()) return;
    this.tournamentService.storage().subscribe({
      next: (storage) => {
        this.storage.set(storage);
      },
      error: (e) => console.error('Computing the disk space failed', e),
    });
  }

  /**
   * Triggers the 'sync_videos' action on a tournament.
   *
   * @param tournament - Target tournament.
   */
  onSyncVideos(tournament: Tournament): void {
    this.tournamentService.syncVideos(tournament, {}).subscribe({
      next: () => {},
      error: (e) => {
        console.error('sync_videos failed', e);
      },
    });
  }

  /**
   * Triggers the 'youtube_update' action on a tournament.
   *
   * @param tournament - Target tournament.
   */
  onYoutubeUpdate(tournament: Tournament): void {
    this.tournamentService.youtubeUpdate(tournament, {}).subscribe({
      next: () => {},
      error: (e) => {
        console.error('youtube_update failed', e);
      },
    });
  }

  /** The creation form, in a window: it is rarely used. */
  openCreateDialog(): void {
    this.createVisible.set(true);
  }

  /** A tournament's less used actions, in its « ⋯ » menu. */
  setMoreItems(tournament: Tournament): void {
    this.moreItems = [
      {
        label: this.i18n.t('tournaments.syncVideos'),
        command: () => this.onSyncVideos(tournament),
      },
      {
        label: this.i18n.t('tournaments.updateYoutube'),
        command: () => this.onYoutubeUpdate(tournament),
      },
    ];
  }

  onTournamentCreated(created: Tournament | null) {
    if (!created) return;
    this.createVisible.set(false);
    const next = [created, ...this.tournaments()];
    this.tournaments.set(next);
    this.total.set(this.total() + 1);
  }

  private loadFirstPage(): void {
    this.tournamentService.listPage(0, this.pageSize).subscribe({
      next: (data) => {
        this.replaceItems(data);
        if (data.next) {
          this.loadNextPages(data.next);
        }
      },
      error: (e) => {
        console.error('Loading the tournaments failed', e);
      },
    });
  }

  private loadNextPages(nextUrl: string): void {
    if (this.loadingMore) {
      return;
    }
    this.loadingMore = true;
    this.tournamentService.listPaginated(nextUrl).subscribe({
      next: (data) => {
        this.appendItems(data.items);
        this.total.set(data.count);
        this.loadingMore = false;
        if (data.next) {
          this.loadNextPages(data.next);
        }
      },
      error: (e) => {
        this.loadingMore = false;
        console.error('Loading the tournaments failed', e);
      },
    });
  }

  private replaceItems(data: PaginatedResult<Tournament>): void {
    this.tournaments.set(data.items);
    this.total.set(data.count);
  }

  private appendItems(items: Tournament[]): void {
    if (items.length === 0) {
      return;
    }
    const existing = this.tournaments();
    const seen = new Set(existing.map((item) => item.pk));
    const appended = items.filter((item) => !seen.has(item.pk));
    if (appended.length === 0) {
      return;
    }
    const merged = [...existing, ...appended];
    this.tournaments.set(merged);
  }
}

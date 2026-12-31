import { Routes } from '@angular/router';
import { TournamentViewComponent } from './tournaments-view/tournament-view.component';
import { TournamentGamesViewComponent } from './tournament-games-view/tournament-games-view';
import { GameMiniatureComponent } from './game-miniature/game-miniature';
import { TournamentEditGamesView } from './tournament-edit-games-view/tournament-edit-games-view';
import { GameEditComponent } from './game-edit/game-edit';
import { RenderQueueComponent } from './render-queue/render-queue';
import { GamesOverviewComponent } from './games-overview/games-overview';
import { YoutubeVideosComponent } from './youtube-videos/youtube-videos';
import { GameFilesPageComponent } from './game-files/game-files-page';
import { SdCardPageComponent } from './sd-card/sd-card-page';
import { CardValidationComponent } from './sd-card/card-validation';

import { LoginComponent } from './login/login';
import { authGuard } from './core/auth/auth.guard';

export const routes: Routes = [
  { path: 'login', component: LoginComponent },
  // What a visitor without an account sees: the list of the tournaments.
  { path: '', redirectTo: 'tournaments', pathMatch: 'full' },
  { path: 'tournaments', component: TournamentViewComponent },
  {
    path: '',
    canActivate: [authGuard],
    children: [
      { path: 'games', component: GamesOverviewComponent },
      { path: 'tournament/games', component: TournamentGamesViewComponent },
      { path: 'tournament/video-editing', component: TournamentEditGamesView },
      { path: 'tournament/sd-card', component: SdCardPageComponent },
      {
        path: 'tournament/sd-card/validate',
        component: CardValidationComponent,
      },

      { path: 'game', component: GameMiniatureComponent },
      { path: 'game-edit', component: GameEditComponent },
      { path: 'game-files', component: GameFilesPageComponent },
      { path: 'render-queue', component: RenderQueueComponent },
      { path: 'youtube', component: YoutubeVideosComponent },
    ],
  },
];

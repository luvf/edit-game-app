import {
  Component,
  DestroyRef,
  computed,
  inject,
  OnInit,
  signal,
} from '@angular/core';
import { takeUntilDestroyed, toSignal } from '@angular/core/rxjs-interop';
import { FormsModule } from '@angular/forms';
import {
  NavigationEnd,
  Router,
  RouterLink,
  RouterLinkActive,
  RouterOutlet,
} from '@angular/router';
import { SelectButtonModule } from 'primeng/selectbutton';
import { TranslocoPipe } from '@jsverse/transloco';
import { ButtonModule } from 'primeng/button';
import { catchError, filter, map, of, startWith, switchMap, timer } from 'rxjs';
import { NavLink, NavService } from './core/services/nav.service';
import { ThemeService } from './core/services/theme.service';
import { RenderQueueService } from './core/services/misc-hateoas-models.service';
import { ReauthDialogComponent } from './core/auth/reauth-dialog';
import { AuthService } from './core/auth/auth.service';
import { I18nService, Lang, LANG_NAMES, LANGS } from './core/i18n/i18n.service';

/** How often the navigation reads the render queue state again. */
const QUEUE_POLL_MS = 15_000;

/** What the render queue badge shows, from the counts per status. */
export function queueBadge(counts: Record<string, number>): {
  active: number;
  pending: number;
  failed: number;
} {
  const active = (counts['WAITING'] ?? 0) + (counts['RUNNING'] ?? 0);
  return {
    active,
    // What is left to do: queued or running, plus not started yet.
    pending: active + (counts['CREATED'] ?? 0),
    failed: counts['FAILED'] ?? 0,
  };
}

@Component({
  selector: 'app-root',
  imports: [
    FormsModule,
    RouterLink,
    RouterLinkActive,
    RouterOutlet,
    ButtonModule,
    SelectButtonModule,
    TranslocoPipe,
    ReauthDialogComponent,
  ],
  templateUrl: './app.html',
  styleUrl: './app.css',
})
export class App implements OnInit {
  protected readonly title = signal('frontend');
  protected readonly navService = inject(NavService);
  private readonly renderQueue = inject(RenderQueueService);
  private readonly destroyRef = inject(DestroyRef);
  navLinks = () => this.navService.links();
  navActions = () => this.navService.actionLinks();
  protected readonly themeService = inject(ThemeService);
  protected readonly auth = inject(AuthService);
  protected readonly i18n = inject(I18nService);
  protected readonly langOptions = LANGS.map((value) => ({
    value,
    label: value,
    name: LANG_NAMES[value],
  }));
  protected readonly hasContext = computed(
    () => this.navService.actionLinks().length > 0,
  );
  private readonly router = inject(Router);
  /** The page's path, without its parameters. */
  private readonly path = toSignal(
    this.router.events.pipe(
      filter((event) => event instanceof NavigationEnd),
      startWith(null),
      map(() => this.router.url.split(/[?#]/)[0]),
    ),
    { initialValue: '' },
  );
  /** The views of the page, with their text in the active language. */
  protected readonly viewOptions = computed(() =>
    this.navService
      .views()
      .map((view) => ({ ...view, label: this.linkLabel(view) })),
  );
  /** The active view: the one whose link is the page's path. */
  protected readonly activeView = computed(() =>
    this.viewOptions().find((view) => viewPath(view) === this.path()),
  );

  protected linkLabel(link: NavLink): string {
    return link.labelKey ? this.i18n.t(link.labelKey) : (link.label ?? '');
  }

  protected chooseLang(lang: Lang): void {
    void this.i18n.choose(lang);
  }

  protected signOut(): void {
    this.auth.logout().subscribe(() => void this.router.navigate(['/login']));
  }

  protected openView(view: NavLink | null): void {
    if (!view || view === this.activeView()) return;
    const commands = [view.routerLink].flat();
    this.router.navigate(commands, { queryParams: view.queryParams });
  }

  /** The jobs queued or running, and those failed. */
  protected readonly queue = signal({ active: 0, pending: 0, failed: 0 });
  protected readonly queueTitle = computed(() => {
    const { active, pending, failed } = this.queue();
    return this.i18n.t('nav.queueTitle', {
      active,
      pending,
      notStarted: pending - active,
      failed,
    });
  });

  ngOnInit(): void {
    timer(0, QUEUE_POLL_MS)
      .pipe(
        // Nothing to ask while nobody is signed in.
        switchMap(() =>
          this.auth.signedIn()
            ? this.renderQueue.counts().pipe(catchError(() => of(null)))
            : of(null),
        ),
        takeUntilDestroyed(this.destroyRef),
      )
      .subscribe((counts) => {
        if (counts) this.queue.set(queueBadge(counts));
      });
  }
}

/** Le chemin d'un lien de vue, comme `router.url` l'ecrit. */
function viewPath(view: NavLink): string {
  return [view.routerLink].flat().join('/').replace(/\/+/g, '/');
}

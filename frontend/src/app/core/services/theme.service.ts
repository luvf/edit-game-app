import {
  DOCUMENT,
  Injectable,
  computed,
  effect,
  inject,
  signal,
} from '@angular/core';

export type Theme = 'light' | 'dark';

const STORAGE_KEY = 'theme';

/**
 * The theme shown. Without a stored choice, it follows the system; a click
 * on the bar's button fixes it, and the choice survives a reload.
 */
@Injectable({ providedIn: 'root' })
export class ThemeService {
  private readonly document = inject(DOCUMENT);
  private readonly media = this.document.defaultView?.matchMedia(
    '(prefers-color-scheme: dark)',
  );
  private readonly systemDark = signal(this.media?.matches ?? false);
  private readonly chosen = signal<Theme | null>(readStoredTheme());

  readonly theme = computed<Theme>(
    () => this.chosen() ?? (this.systemDark() ? 'dark' : 'light'),
  );

  constructor() {
    // PrimeNG reads the dark theme on this class.
    effect(() =>
      this.document.documentElement.classList.toggle(
        'app-dark',
        this.theme() === 'dark',
      ),
    );
    this.media?.addEventListener('change', (event) =>
      this.systemDark.set(event.matches),
    );
  }

  toggle() {
    const next: Theme = this.theme() === 'dark' ? 'light' : 'dark';
    this.chosen.set(next);
    this.document.documentElement.dataset['theme'] = next;
    try {
      localStorage.setItem(STORAGE_KEY, next);
    } catch {
      // Storage unavailable: the choice lasts for the session.
    }
  }
}

function readStoredTheme(): Theme | null {
  try {
    const stored = localStorage.getItem(STORAGE_KEY);
    return stored === 'light' || stored === 'dark' ? stored : null;
  } catch {
    return null;
  }
}

import {
  ApplicationConfig,
  inject,
  provideAppInitializer,
  provideBrowserGlobalErrorListeners,
  provideZonelessChangeDetection,
} from '@angular/core';
import { provideRouter } from '@angular/router';
import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { provideAnimationsAsync } from '@angular/platform-browser/animations/async';
import { providePrimeNG } from 'primeng/config';
import { definePreset } from '@primeuix/themes';
import Aura from '@primeuix/themes/aura';
import { routes } from './app.routes';
import { provideI18n } from './core/i18n/i18n.providers';
import { AuthService } from './core/auth/auth.service';
import { authInterceptor } from './core/auth/auth.interceptor';
import { acceptLanguageInterceptor } from './core/i18n/accept-language.interceptor';

/** Aura, with the app's colour: the cyan of the old theme. */
const AppPreset = definePreset(Aura, {
  semantic: {
    primary: {
      50: '{cyan.50}',
      100: '{cyan.100}',
      200: '{cyan.200}',
      300: '{cyan.300}',
      400: '{cyan.400}',
      500: '{cyan.500}',
      600: '{cyan.600}',
      700: '{cyan.700}',
      800: '{cyan.800}',
      900: '{cyan.900}',
      950: '{cyan.950}',
    },
  },
});

export const appConfig: ApplicationConfig = {
  providers: [
    provideRouter(routes),
    provideHttpClient(
      withInterceptors([acceptLanguageInterceptor, authInterceptor]),
    ),
    provideAnimationsAsync(),
    providePrimeNG({
      theme: {
        preset: AppPreset,
        // ThemeService sets this class when the theme is dark, whether it
        // comes from the system or from the bar's button.
        options: { darkModeSelector: '.app-dark' },
      },
    }),

    provideI18n(),
    // Who is signed in, known before the first page: a visitor sees less.
    provideAppInitializer(() => inject(AuthService).load()),
    provideBrowserGlobalErrorListeners(),
    provideZonelessChangeDetection(),
  ],
};

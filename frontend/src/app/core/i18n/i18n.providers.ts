import { registerLocaleData } from '@angular/common';
import localeDe from '@angular/common/locales/de';
import localeFr from '@angular/common/locales/fr';
import { HttpClient } from '@angular/common/http';
import {
  EnvironmentProviders,
  Injectable,
  inject,
  isDevMode,
  provideAppInitializer,
} from '@angular/core';
import {
  provideTransloco,
  Translation,
  TranslocoLoader,
} from '@jsverse/transloco';
import { DEFAULT_LANG, I18nService, LANGS } from './i18n.service';

registerLocaleData(localeFr);
registerLocaleData(localeDe);

/** Reads `public/i18n/<lang>.json`, served at `/i18n/<lang>.json`. */
@Injectable({ providedIn: 'root' })
export class JsonTranslationLoader implements TranslocoLoader {
  private readonly http = inject(HttpClient);

  getTranslation(lang: string) {
    return this.http.get<Translation>(`i18n/${lang}.json`);
  }
}

/**
 * Transloco set up for the app: one JSON file per language, English as the
 * fallback for any key missing (or left empty) in another language.
 */
export function provideI18n(): EnvironmentProviders[] {
  return [
    ...provideTransloco({
      config: {
        availableLangs: [...LANGS],
        defaultLang: DEFAULT_LANG,
        fallbackLang: DEFAULT_LANG,
        reRenderOnLangChange: true,
        prodMode: !isDevMode(),
        missingHandler: {
          useFallbackTranslation: true,
          logMissingKey: true,
          allowEmpty: false,
        },
      },
      loader: JsonTranslationLoader,
    }),
    provideAppInitializer(() => inject(I18nService).init()),
  ];
}

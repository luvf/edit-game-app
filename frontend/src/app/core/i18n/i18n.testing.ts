import {
  EnvironmentProviders,
  importProvidersFrom,
  inject,
  provideEnvironmentInitializer,
} from '@angular/core';
import { TranslocoService, TranslocoTestingModule } from '@jsverse/transloco';
import de from '../../../../public/i18n/de.json';
import en from '../../../../public/i18n/en.json';
import fr from '../../../../public/i18n/fr.json';
import { DEFAULT_LANG, I18nService, Lang, LANGS, Msg } from './i18n.service';
import './i18n.providers';

/**
 * Transloco for the specs, with the real translation files loaded at once:
 * a component under test shows the texts of `lang` (French by default, the
 * language the specs were written in).
 */
export function provideI18nTesting(lang: Lang = 'fr'): EnvironmentProviders[] {
  return [
    importProvidersFrom(
      TranslocoTestingModule.forRoot({
        langs: { en, fr, de },
        translocoConfig: {
          availableLangs: [...LANGS],
          defaultLang: lang,
          fallbackLang: DEFAULT_LANG,
          missingHandler: { useFallbackTranslation: true },
        },
        preloadLangs: true,
      }),
    ),
    provideEnvironmentInitializer(() => {
      inject(TranslocoService).setActiveLang(lang);
      inject(I18nService).lang.set(lang);
    }),
  ];
}

const FILES: Record<Lang, unknown> = { en, fr, de };

/** The text of a key in a translation file, `{{values}}` filled in. */
function lookup(lang: Lang, key: string): string | undefined {
  let node: unknown = FILES[lang];
  for (const part of key.split('.')) {
    node = (node as Record<string, unknown> | undefined)?.[part];
  }
  return typeof node === 'string' && node ? node : undefined;
}

/**
 * A translate function for specs of plain functions, without TestBed: the
 * text of `lang`, else English, like the app.
 */
export function translateIn(
  lang: Lang = 'fr',
): (key: string, params?: Record<string, unknown>) => string {
  return (key, params) => {
    const text = lookup(lang, key) ?? lookup(DEFAULT_LANG, key) ?? key;
    return text.replace(/\{\{\s*(\w+)\s*\}\}/g, (_, name: string) =>
      String(params?.[name] ?? ''),
    );
  };
}

/** A `Msg` in `lang`, for specs of plain functions; empty for none. */
export function msgIn(
  lang: Lang = 'fr',
): (message: Msg | null | undefined) => string {
  const t = translateIn(lang);
  const show = (message: Msg | null | undefined): string => {
    if (!message) return '';
    if (!message.key) return message.text ?? '';
    const params = Object.fromEntries(
      Object.entries(message.params ?? {}).map(([name, value]) => [
        name,
        value && typeof value === 'object' && 'key' in value
          ? show(value as Msg)
          : value,
      ]),
    );
    return t(message.key, params);
  };
  return show;
}

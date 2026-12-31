import { DOCUMENT, Injectable, inject, signal } from '@angular/core';
import { TranslocoService } from '@jsverse/transloco';
import { PrimeNG } from 'primeng/config';
import { firstValueFrom } from 'rxjs';

/** The languages the interface is translated into. English is the reference. */
export const LANGS = ['en', 'fr', 'de'] as const;
export type Lang = (typeof LANGS)[number];
export const DEFAULT_LANG: Lang = 'en';

/** Each language named in itself, for the language picker. */
export const LANG_NAMES: Record<Lang, string> = {
  en: 'English',
  fr: 'Français',
  de: 'Deutsch',
};

const STORAGE_KEY = 'lang';

/**
 * A message to translate later, where it is shown: a key of the translation
 * files and its values. A value can itself be a `Msg`, translated in turn.
 * `text` is shown as is instead (a message from the server, for example).
 */
export interface Msg {
  key: string;
  params?: Record<string, unknown>;
  text?: string;
}

/** A message shown as is, untranslated. */
export function rawMsg(text: string): Msg {
  return { key: '', text };
}

function isMsg(value: unknown): value is Msg {
  return (
    typeof value === 'object' &&
    value !== null &&
    typeof (value as Msg).key === 'string'
  );
}

/**
 * The interface language. Without a stored choice it follows the browser,
 * falling back to English; the picker in the top bar stores the choice.
 *
 * `t()` reads the `lang` signal, so a `computed` built on it is recomputed
 * when the language changes, and it can be called from event handlers too.
 */
@Injectable({ providedIn: 'root' })
export class I18nService {
  private readonly transloco = inject(TranslocoService);
  private readonly primeng = inject(PrimeNG);
  private readonly document = inject(DOCUMENT);

  /** The active language, set once its translations are loaded. */
  readonly lang = signal<Lang>(DEFAULT_LANG);

  /** Loads the initial language; the app waits for it before rendering. */
  init(): Promise<void> {
    return this.use(initialLang(this.document));
  }

  /** Switches language, after loading its file (and English, the fallback). */
  async use(lang: Lang): Promise<void> {
    await firstValueFrom(this.transloco.load(DEFAULT_LANG));
    await firstValueFrom(this.transloco.load(lang));
    this.transloco.setActiveLang(lang);
    this.lang.set(lang);
    this.document.documentElement.lang = lang;
    this.primeng.setTranslation(this.transloco.translateObject('primeng'));
  }

  /** Switches language and remembers the choice. */
  choose(lang: Lang): Promise<void> {
    try {
      localStorage.setItem(STORAGE_KEY, lang);
    } catch {
      // Storage unavailable: the choice lasts for the session.
    }
    return this.use(lang);
  }

  /** The text of `key` in the active language. */
  t(key: string, params?: Record<string, unknown>): string {
    return this.transloco.translate(key, params, this.lang());
  }

  /** A `Msg` in the active language; empty for none. */
  msg(message: Msg | null | undefined): string {
    if (!message) return '';
    if (!message.key) return message.text ?? '';
    const params = message.params
      ? Object.fromEntries(
          Object.entries(message.params).map(([name, value]) => [
            name,
            isMsg(value) ? this.msg(value) : value,
          ]),
        )
      : undefined;
    return this.t(message.key, params);
  }
}

export function isLang(value: unknown): value is Lang {
  return LANGS.includes(value as Lang);
}

/** The stored choice, else the first browser language we have, else English. */
function initialLang(document: Document): Lang {
  try {
    const stored = localStorage.getItem(STORAGE_KEY);
    if (isLang(stored)) return stored;
  } catch {
    // Storage unavailable: fall through to the browser languages.
  }
  const nav = document.defaultView?.navigator;
  const wanted = nav?.languages?.length ? nav.languages : [nav?.language ?? ''];
  for (const tag of wanted) {
    const base = tag.toLowerCase().split('-')[0];
    if (isLang(base)) return base;
  }
  return DEFAULT_LANG;
}

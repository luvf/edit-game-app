import { HttpInterceptorFn } from '@angular/common/http';
import { inject } from '@angular/core';
import { I18nService } from './i18n.service';

/**
 * Asks the server to answer in the language of the toggle: Django reads
 * `Accept-Language` and translates its messages (errors, warnings) into it.
 * The browser's own header would follow the browser, not the toggle.
 */
export const acceptLanguageInterceptor: HttpInterceptorFn = (request, next) => {
  const lang = inject(I18nService).lang();
  return next(request.clone({ setHeaders: { 'Accept-Language': lang } }));
};

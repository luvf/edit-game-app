import {
  HttpErrorResponse,
  HttpInterceptorFn,
  HttpRequest,
} from '@angular/common/http';
import { inject } from '@angular/core';
import { catchError, switchMap, throwError } from 'rxjs';
import { AuthService } from './auth.service';

const SAFE_METHODS = ['GET', 'HEAD', 'OPTIONS'];
const COOKIE = 'XSRF-TOKEN';
const HEADER = 'X-XSRF-TOKEN';

/** The value of the CSRF cookie the server set, if any. */
export function csrfToken(cookies: string): string | null {
  for (const part of cookies.split(';')) {
    const [name, ...value] = part.trim().split('=');
    if (name === COOKIE) return decodeURIComponent(value.join('='));
  }
  return null;
}

/** Whether the request goes to the page's own server (cookies go there). */
function sameOrigin(request: HttpRequest<unknown>): boolean {
  if (!/^https?:\/\//i.test(request.url)) return true;
  return new URL(request.url).origin === window.location.origin;
}

/**
 * Sends the session's CSRF token back on every change (Angular only does it
 * for relative addresses, and the API's links are absolute). When the server
 * says nobody is signed in any more, the request waits for the user to sign
 * in again (see `AuthService.waitForReauth`) and is then sent again.
 */
export const authInterceptor: HttpInterceptorFn = (request, next) => {
  const auth = inject(AuthService);
  const send = (req: HttpRequest<unknown>) => {
    // Read at each sending: the signing in again made a new token.
    const token = csrfToken(document.cookie);
    if (!SAFE_METHODS.includes(req.method) && token && sameOrigin(req)) {
      req = req.clone({ setHeaders: { [HEADER]: token } });
    }
    return next(req);
  };
  return send(request).pipe(
    catchError((error: unknown) => {
      const notSignedIn =
        error instanceof HttpErrorResponse &&
        !request.url.includes('/api/auth/') &&
        isSessionError(error);
      if (!notSignedIn || !auth.signedIn()) return throwError(() => error);
      // Ask for the password on the page, then send the request again.
      return auth.waitForReauth().pipe(
        switchMap(() => send(request)),
        catchError(() => throwError(() => error)),
      );
    }),
  );
};

/** DRF answers "Authentication credentials were not provided" to the signed out. */
function isSessionError(error: HttpErrorResponse): boolean {
  const detail = String(error.error?.detail ?? '');
  return error.status === 401 || /credentials|authenticat/i.test(detail);
}

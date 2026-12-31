import { inject } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';
import { AuthService } from './auth.service';

/** Lets a signed-in user in; the others go to the login page. */
export const authGuard: CanActivateFn = async (_route, state) => {
  const auth = inject(AuthService);
  await auth.load();
  if (auth.signedIn()) return true;
  return inject(Router).createUrlTree(['/login'], {
    queryParams: { next: state.url },
  });
};

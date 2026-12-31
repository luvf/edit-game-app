import { Directive, HostListener, inject, input } from '@angular/core';
import { Router } from '@angular/router';

/**
 * What, in a row, keeps its own click: a link (the row's label is one, for
 * the « open in a new tab » menu), a button, a checkbox, a list.
 */
const OWN_CLICK =
  'a, button, input, select, textarea, label, [role="checkbox"], .p-checkbox, .p-select';

/** Did the click aim at an element that has its own click? */
export function hasOwnClick(target: EventTarget | null): boolean {
  return target instanceof Element && target.closest(OWN_CLICK) !== null;
}

/** Ctrl, Cmd or Shift: as on a link, the element opens apart. */
export function opensApart(event: MouseEvent): boolean {
  return event.ctrlKey || event.metaKey || event.shiftKey;
}

/**
 * A list row that opens its element: a click opens it here, Ctrl/Cmd +
 * click or a middle click in a new tab, like a link. The row's label is a
 * real link next to it, for the right click.
 *
 * Use: `<tr appRowLink="/game-edit" [rowLinkParams]="{ url }">`.
 */
@Directive({
  selector: '[appRowLink]',
  host: { class: 'row-link' },
})
export class RowLinkDirective {
  /** La page de l'element ; null, la ligne n'ouvre rien. */
  readonly appRowLink = input.required<string | null>();
  readonly rowLinkParams = input<Record<string, string | null | undefined>>({});
  private readonly router = inject(Router);

  /** L'adresse de l'element, null s'il n'en a pas. */
  url(): string | null {
    const path = this.appRowLink();
    const params = this.rowLinkParams();
    if (!path || Object.values(params).some((value) => !value)) return null;
    return this.router.serializeUrl(
      this.router.createUrlTree([path], { queryParams: params }),
    );
  }

  @HostListener('click', ['$event'])
  onClick(event: MouseEvent): void {
    if (hasOwnClick(event.target)) return;
    const url = this.url();
    if (!url) return;
    if (opensApart(event)) {
      window.open(url, '_blank');
      return;
    }
    this.router.navigateByUrl(url);
  }

  /** The middle click: a new tab. */
  @HostListener('auxclick', ['$event'])
  onAuxClick(event: MouseEvent): void {
    if (event.button !== 1 || hasOwnClick(event.target)) return;
    const url = this.url();
    if (!url) return;
    event.preventDefault();
    window.open(url, '_blank');
  }

  /** No autoscroll on a middle click on the row. */
  @HostListener('mousedown', ['$event'])
  onMouseDown(event: MouseEvent): void {
    if (event.button === 1 && !hasOwnClick(event.target)) {
      event.preventDefault();
    }
  }
}

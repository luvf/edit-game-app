import { Directive, ElementRef, HostListener, inject } from '@angular/core';

/**
 * The wheel scrolls the page's table wherever it turns: over the filters
 * above too, not only over the table. The table (a scrolling `p-table`)
 * stays the only thing scrolling; the page itself fits in the window.
 */
@Directive({ selector: '[appWheelToTable]' })
export class WheelToTableDirective {
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);

  @HostListener('wheel', ['$event'])
  onWheel(event: WheelEvent): void {
    const target = event.target as HTMLElement | null;
    // Already in what scrolls, or in a list scrolling on its own: nothing to do.
    if (target?.closest('.p-virtualscroller, .p-datatable-table-container')) {
      return;
    }
    if (target?.closest('.p-select-overlay, .p-listbox-list, textarea')) return;
    const scroller = this.host.nativeElement.querySelector<HTMLElement>(
      '.p-virtualscroller, .p-datatable-table-container',
    );
    if (!scroller) return;
    // In lines or pages depending on the mouse: brought back to pixels.
    const unit =
      event.deltaMode === WheelEvent.DOM_DELTA_LINE
        ? 16
        : event.deltaMode === WheelEvent.DOM_DELTA_PAGE
          ? scroller.clientHeight
          : 1;
    scroller.scrollBy({ top: event.deltaY * unit, left: event.deltaX * unit });
    event.preventDefault();
  }
}

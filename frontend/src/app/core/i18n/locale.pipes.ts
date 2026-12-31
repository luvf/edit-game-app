import { formatDate, formatNumber } from '@angular/common';
import { Pipe, PipeTransform, inject } from '@angular/core';
import { I18nService } from './i18n.service';

/**
 * A date in the active language. `format` names an entry of `formats` in the
 * translation files (`dateTime`, `shortDate`...), so each language can write
 * its own pattern.
 */
@Pipe({ name: 'appDate', pure: false })
export class AppDatePipe implements PipeTransform {
  private readonly i18n = inject(I18nService);

  transform(
    value: string | number | Date | null | undefined,
    format: string,
  ): string {
    if (value === null || value === undefined || value === '') return '';
    const pattern = this.i18n.t(`formats.${format}`);
    return formatDate(value, pattern, this.i18n.lang());
  }
}

/** A number with the active language's separators, like `DecimalPipe`. */
@Pipe({ name: 'appNumber', pure: false })
export class AppNumberPipe implements PipeTransform {
  private readonly i18n = inject(I18nService);

  transform(
    value: number | string | null | undefined,
    digitsInfo?: string,
  ): string {
    if (value === null || value === undefined || value === '') return '';
    const number = typeof value === 'number' ? value : Number(value);
    if (Number.isNaN(number)) return '';
    return formatNumber(number, this.i18n.lang(), digitsInfo);
  }
}

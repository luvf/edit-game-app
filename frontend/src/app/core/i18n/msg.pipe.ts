import { Pipe, PipeTransform, inject } from '@angular/core';
import { I18nService, Msg } from './i18n.service';

/** Shows a `Msg` in the active language: `{{ state | msg }}`. */
@Pipe({ name: 'msg', pure: false })
export class MsgPipe implements PipeTransform {
  private readonly i18n = inject(I18nService);

  transform(message: Msg | null | undefined): string {
    return this.i18n.msg(message);
  }
}

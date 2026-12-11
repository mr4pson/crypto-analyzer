import { formatNumber } from '@angular/common';
import { inject, LOCALE_ID, Pipe, type PipeTransform } from '@angular/core';

@Pipe({ name: 'tradeNumber' })
export class TradeNumberPipe implements PipeTransform {
  private readonly locale = inject(LOCALE_ID);

  transform(value: number, kind: 'price' | 'quantity'): string {
    const magnitude = Math.abs(value);
    if (kind === 'price') {
      return formatNumber(value, this.locale, magnitude > 0 && magnitude < 0.01 ? '1.2-8' : '1.2-2');
    }
    return formatNumber(value, this.locale, magnitude > 0 && magnitude < 0.00000001 ? '1.0-12' : '1.0-8');
  }
}

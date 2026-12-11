import type { Candle } from '@crypto-analyzer/core';

/** Wilder ATR. The first true range uses the previous candle's close. */
export function atr(candles: readonly Candle[], period: number): number | undefined {
  if (!Number.isInteger(period) || period < 1) throw new RangeError('period must be a positive integer');
  if (candles.length <= period) return undefined;

  let value = 0;
  for (let index = 1; index < candles.length; index++) {
    const { high, low } = candles[index];
    const previousClose = candles[index - 1].close;
    const range = Math.max(high - low, Math.abs(high - previousClose), Math.abs(low - previousClose));
    value = index <= period ? value + range / period : (value * (period - 1) + range) / period;
  }
  return value;
}

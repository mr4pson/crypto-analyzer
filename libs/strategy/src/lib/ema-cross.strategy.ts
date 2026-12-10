import { ema } from '@crypto-analyzer/indicators';
import type { Candle, Signal, Timeframe } from '@crypto-analyzer/core';
import type { MarketContext, Strategy } from './strategy';

export interface EmaCrossParams {
  timeframe: Timeframe;
  fast: number;
  slow: number;
}

/** Long-only EMA crossover. A reference implementation, not a profitable one. */
export class EmaCrossStrategy implements Strategy {
  readonly id = 'ema-cross';

  constructor(readonly params: Readonly<EmaCrossParams>) {
    if (params.fast >= params.slow) {
      throw new RangeError('fast period must be less than slow period');
    }
  }

  onCandle(ctx: MarketContext): Signal | null {
    const { timeframe, slow } = this.params;
    const signal = this.evaluateCandles(ctx.candles(timeframe, slow + 2), ctx.symbol);
    if (signal?.action === 'open_long' && !ctx.position) return signal;
    if (signal?.action === 'close_long' && ctx.position) return signal;
    return null;
  }

  evaluateCandles(candles: readonly Candle[], symbol: string): Signal | null {
    const { fast, slow } = this.params;
    if (candles.length < slow + 1) return null;

    const closes = candles.map((c) => c.close);
    const f = ema(closes, fast);
    const s = ema(closes, slow);
    const n = closes.length - 1;
    const crossedUp = f[n - 1] <= s[n - 1] && f[n] > s[n];
    const crossedDown = f[n - 1] >= s[n - 1] && f[n] < s[n];

    if (crossedUp) {
      return {
        symbol,
        action: 'open_long',
        reason: 'fast EMA crossed above slow EMA',
      };
    }
    if (crossedDown) {
      return {
        symbol,
        action: 'close_long',
        reason: 'fast EMA crossed below slow EMA',
      };
    }
    return null;
  }
}

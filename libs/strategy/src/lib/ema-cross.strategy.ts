import { atr, ema, sma } from '@crypto-analyzer/indicators';
import { roundSpotAmount, type Candle, type Signal, type Timeframe } from '@crypto-analyzer/core';
import type { MarketContext, Strategy } from './strategy';

export interface EmaCrossParams {
  timeframe: Timeframe;
  fast: number;
  slow: number;
  marketRegimeFilter?: boolean;
  atrStop?: boolean;
}

const REGIME_PERIOD = 50;
const ATR_PERIOD = 14;
const ATR_WINDOW = ATR_PERIOD * 4 + 1;
const ATR_MULTIPLIER = 2;

/** Long-only EMA crossover. A reference implementation, not a profitable one. */
export class EmaCrossStrategy implements Strategy {
  readonly id = 'ema-cross';

  constructor(readonly params: Readonly<EmaCrossParams>) {
    if (params.fast >= params.slow) {
      throw new RangeError('fast period must be less than slow period');
    }
  }

  onCandle(ctx: MarketContext): Signal | null {
    const signal = this.evaluateCandles(ctx.candles(this.params.timeframe, this.historyLength), ctx.symbol);
    if (signal?.action === 'open_long' && !ctx.position) return signal;
    if (signal?.action === 'close_long' && ctx.position) return signal;
    return null;
  }

  get historyLength(): number {
    return Math.max(this.params.slow + 2, this.minimumEntryHistory);
  }

  get minimumEntryHistory(): number {
    const { slow, marketRegimeFilter, atrStop } = this.params;
    return Math.max(slow + 1, marketRegimeFilter ? REGIME_PERIOD : 0, atrStop ? ATR_WINDOW : 0);
  }

  evaluateCandles(candles: readonly Candle[], symbol: string): Signal | null {
    return this.evaluateDecision(candles, symbol).signal;
  }

  evaluateDecision(candles: readonly Candle[], symbol: string): { signal: Signal | null; reason: string | null } {
    if (candles.length < this.params.slow + 1) {
      return { signal: null, reason: 'Insufficient contiguous candle history' };
    }
    // Keep the EMA window identical when adding the longer indicator windows.
    const signal = this.crossover(candles.slice(-(this.params.slow + 2)), symbol);
    if (signal?.action !== 'open_long') return { signal, reason: signal?.reason ?? null };

    if (this.params.marketRegimeFilter) {
      const closes = candles.slice(-REGIME_PERIOD).map((candle) => candle.close);
      const average = sma(closes, REGIME_PERIOD)[REGIME_PERIOD - 1];
      if (average === undefined) return { signal: null, reason: 'Insufficient SMA 50 history for entry' };
      if (!(closes[REGIME_PERIOD - 1] > average)) {
        return { signal: null, reason: 'Market regime blocks long entry below or at SMA 50' };
      }
    }
    if (this.params.atrStop) {
      const value = candles.length >= ATR_WINDOW ? atr(candles.slice(-ATR_WINDOW), ATR_PERIOD) : undefined;
      const distance = roundSpotAmount(ATR_MULTIPLIER * (value ?? 0));
      if (!Number.isFinite(distance) || distance <= 0) {
        return { signal: null, reason: 'ATR unavailable for entry' };
      }
      return { signal: { ...signal, stopDistance: distance }, reason: signal.reason };
    }
    return { signal, reason: signal.reason };
  }

  private crossover(candles: readonly Candle[], symbol: string): Signal | null {
    const { fast, slow } = this.params;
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

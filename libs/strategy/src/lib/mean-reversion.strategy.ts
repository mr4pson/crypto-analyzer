import type { Candle, Signal, Timeframe } from '@crypto-analyzer/core';
import type { MarketContext, Strategy } from './strategy';

const PERIOD = 20;
const LOWER_BAND_DEVIATIONS = 2;

/** Long-only recovery from the lower band, with an exit at the moving mean. */
export class MeanReversionStrategy implements Strategy {
  readonly id = 'mean-reversion';
  readonly minimumEntryHistory = PERIOD + 1;
  readonly historyLength = this.minimumEntryHistory;

  constructor(readonly params: Readonly<{ timeframe: Timeframe }>) {}

  onCandle(context: MarketContext): Signal | null {
    const signal = this.evaluateCandles(context.candles(this.params.timeframe, this.historyLength), context.symbol);
    if (signal?.action === 'open_long' && !context.position) return signal;
    if (signal?.action === 'close_long' && context.position) return signal;
    return null;
  }

  evaluateCandles(candles: readonly Candle[], symbol: string): Signal | null {
    if (candles.length < this.historyLength) return null;
    const closes = candles.slice(-this.historyLength).map(({ close }) => close);
    const previous = closes[PERIOD - 1];
    const current = closes[PERIOD];
    const priorBand = bands(closes.slice(0, PERIOD));
    const currentBand = bands(closes.slice(1));
    if (previous < priorBand.mean && current >= currentBand.mean) {
      return { symbol, action: 'close_long', reason: 'Price reached the 20-candle mean' };
    }
    if (previous <= priorBand.lower && current > previous && current > currentBand.lower && current < currentBand.mean) {
      return { symbol, action: 'open_long', reason: 'Price recovered above the lower Bollinger Band' };
    }
    return null;
  }
}

function bands(closes: readonly number[]) {
  const mean = closes.reduce((sum, close) => sum + close, 0) / closes.length;
  const variance = closes.reduce((sum, close) => sum + (close - mean) ** 2, 0) / closes.length;
  return { mean, lower: mean - LOWER_BAND_DEVIATIONS * Math.sqrt(variance) };
}

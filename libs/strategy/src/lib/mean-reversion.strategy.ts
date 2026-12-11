import type { Candle, Signal, Timeframe } from '@crypto-analyzer/core';
import type { MarketContext, Strategy } from './strategy';

const PERIOD = 20;
const LOWER_BAND_DEVIATIONS = 2;
const SIDEWAYS_PERIOD = 168;
const MAX_DRIFT = 0.03;
const MAX_EFFICIENCY = 0.08;

export interface MeanReversionParams {
  timeframe: Timeframe;
  sidewaysFilter?: boolean;
}

/** Long-only recovery from the lower band, with an exit at the moving mean. */
export class MeanReversionStrategy implements Strategy {
  readonly id = 'mean-reversion';

  constructor(readonly params: Readonly<MeanReversionParams>) {}

  get minimumEntryHistory(): number {
    return (this.params.sidewaysFilter ? SIDEWAYS_PERIOD : PERIOD) + 1;
  }

  get historyLength(): number {
    return this.minimumEntryHistory;
  }

  onCandle(context: MarketContext): Signal | null {
    const signal = this.evaluateCandles(context.candles(this.params.timeframe, this.historyLength), context.symbol);
    if (signal?.action === 'open_long' && !context.position) return signal;
    if (signal?.action === 'close_long' && context.position) return signal;
    return null;
  }

  evaluateCandles(candles: readonly Candle[], symbol: string): Signal | null {
    if (candles.length <= PERIOD) return null;
    const closes = candles.slice(-(PERIOD + 1)).map(({ close }) => close);
    const previous = closes[PERIOD - 1];
    const current = closes[PERIOD];
    const priorBand = bands(closes.slice(0, PERIOD));
    const currentBand = bands(closes.slice(1));
    if (previous < priorBand.mean && current >= currentBand.mean) {
      return { symbol, action: 'close_long', reason: 'Price reached the 20-candle mean' };
    }
    if (previous <= priorBand.lower && current > previous && current > currentBand.lower && current < currentBand.mean) {
      if (this.params.sidewaysFilter && !isSideways(candles)) return null;
      return { symbol, action: 'open_long', reason: 'Price recovered above the lower Bollinger Band' };
    }
    return null;
  }
}

/** Uses a trailing window ending at the closed signal candle. */
function isSideways(candles: readonly Candle[]): boolean {
  if (candles.length <= SIDEWAYS_PERIOD) return false;
  const tail = candles.slice(-(SIDEWAYS_PERIOD + 1));
  const first = tail[0].close;
  let previous = first;
  let path = 0;
  for (const { close } of tail) {
    if (!Number.isFinite(close) || close <= 0) return false;
    path += Math.abs(Math.log(close / previous));
    previous = close;
  }
  const ratio = previous / first;
  const efficiency = path > 0 ? Math.abs(Math.log(ratio)) / path : 0;
  return Math.abs(ratio - 1) <= MAX_DRIFT && efficiency <= MAX_EFFICIENCY;
}

function bands(closes: readonly number[]) {
  const mean = closes.reduce((sum, close) => sum + close, 0) / closes.length;
  const variance = closes.reduce((sum, close) => sum + (close - mean) ** 2, 0) / closes.length;
  return { mean, lower: mean - LOWER_BAND_DEVIATIONS * Math.sqrt(variance) };
}

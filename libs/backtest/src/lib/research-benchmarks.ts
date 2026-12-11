import { timeframeToMs, type Candle, type FeeModel, type SignalAction, type Timeframe } from '@crypto-analyzer/core';
import type { Strategy } from '@crypto-analyzer/strategy';
import { seededRandom } from './research-random';

export interface EquityPoint {
  /** Opening timestamp of the candle whose close was used for this valuation. */
  openTime: number;
  equity: number;
}

export function cashBenchmark(candles: readonly Candle[], initialCash: number): EquityPoint[] {
  checkCapital(initialCash);
  return candles.map(({ openTime }) => ({ openTime, equity: initialCash }));
}

/** Equal allocations at the first open, valued at each close with no terminal sale. */
export function buyAndHoldBenchmark(
  markets: readonly (readonly Candle[])[],
  initialCash: number,
  fees: Pick<FeeModel, 'takerFee' | 'slippage'>,
): EquityPoint[] {
  checkCapital(initialCash);
  if (!markets.length || !markets[0].length) throw new RangeError('buy and hold requires at least one market and candle');
  if (!Number.isFinite(fees.takerFee) || fees.takerFee < 0 || !Number.isFinite(fees.slippage) || fees.slippage < 0) {
    throw new RangeError('buy and hold requires finite, nonnegative costs');
  }
  const timeline = markets[0];
  const allocation = initialCash / markets.length;
  const quantities = markets.map((candles) => {
    const first = candles[0];
    if (candles.length !== timeline.length || candles.some((candle, index) => candle.openTime !== timeline[index].openTime)) {
      throw new RangeError('buy-and-hold markets must share the same candle timestamps');
    }
    if (!Number.isFinite(first.open) || first.open <= 0) throw new RangeError('buy and hold requires a positive opening price');
    return allocation / (first.open * (1 + fees.slippage) * (1 + fees.takerFee));
  });
  return timeline.map(({ openTime }, index) => ({
    openTime,
    equity: markets.reduce((sum, candles, market) => {
      const { close } = candles[index];
      if (!Number.isFinite(close) || close <= 0) throw new RangeError('buy and hold requires positive closing prices');
      return sum + close * quantities[market];
    }, 0),
  }));
}

function checkCapital(initialCash: number): void {
  if (!Number.isFinite(initialCash) || initialCash <= 0) throw new RangeError('initial cash must be finite and positive');
}

export interface ScheduledTrade {
  entryTime: number;
  exitTime: number;
}

/** Randomizes the order and spacing of non-overlapping positive-length planned holds. */
export function randomEntryBenchmark(
  candles: readonly Candle[],
  timeframe: Timeframe,
  options: { warmupCandles: number; holdingBars: readonly number[]; seed: number },
): { schedule: ScheduledTrade[]; strategy: Strategy } {
  const { warmupCandles, holdingBars, seed } = options;
  const step = timeframeToMs(timeframe);
  if (!Number.isInteger(warmupCandles) || warmupCandles < 1 || warmupCandles >= candles.length) {
    throw new RangeError('random entries require a decision candle and a trading range');
  }
  if (candles.some((candle, index) => index > 0 && candle.openTime - candles[index - 1].openTime !== step)) {
    throw new RangeError('random entries require a contiguous candle series');
  }
  if (holdingBars.some((duration) => !Number.isSafeInteger(duration) || duration < 1)) {
    throw new RangeError('holding periods must have positive integer bar counts');
  }
  const duration = holdingBars.reduce((sum, bars) => sum + bars + 1, 0);
  const slack = candles.length - warmupCandles - duration;
  if (slack < 0) throw new RangeError('holding periods do not fit in the trading range');
  const random = seededRandom(seed);
  const shuffled = [...holdingBars];
  for (let index = shuffled.length - 1; index > 0; index--) {
    const swap = Math.floor(random() * (index + 1));
    [shuffled[index], shuffled[swap]] = [shuffled[swap], shuffled[index]];
  }

  // Choose separator positions uniformly. The gaps are spare bars before, between and after trades.
  const separators = new Set<number>();
  for (let index = slack; index < slack + shuffled.length; index++) {
    const sample = Math.floor(random() * (index + 1));
    separators.add(separators.has(sample) ? index : sample);
  }
  const actions = new Map<number, SignalAction>();
  let cursor = warmupCandles;
  const schedule = [...separators].sort((a, b) => a - b).map((separator, index) => {
    const entry = cursor + separator - index;
    const exit = entry + shuffled[index];
    cursor += shuffled[index] + 1;
    actions.set(candles[entry - 1].openTime, 'open_long');
    actions.set(candles[exit - 1].openTime, 'close_long');
    return { entryTime: candles[entry].openTime, exitTime: candles[exit].openTime };
  });
  const strategy: Strategy = {
    id: 'random-entry-benchmark',
    params: { seed, warmupCandles, holdingBars },
    onCandle: ({ now, symbol }) => {
      const action = actions.get(now);
      return action ? { symbol, action, reason: 'Seeded benchmark schedule' } : null;
    },
  };
  return { schedule, strategy };
}

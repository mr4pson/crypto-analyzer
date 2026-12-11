import { getRiskProfileSpec, SPOT_EXECUTION_VERSION, type Candle } from '@crypto-analyzer/core';
import { runBacktest } from './backtest';
import { buyAndHoldBenchmark, cashBenchmark, randomEntryBenchmark } from './research-benchmarks';
import { pairedBlockBootstrap } from './research-bootstrap';
import { measureDailyEquity } from './research-metrics';

const day = 86_400_000;
const tape = (prices: readonly number[]): Candle[] => prices.map((price, index) => ({
  openTime: index * day, open: price, high: price, low: price, close: price, volume: 1,
}));

it('charges buy-and-hold execution costs once and marks an equal-weight basket without rebalancing', () => {
  const first = tape([10, 20]);
  const next = tape([20, 10]);
  const initial = 1000;
  expect(cashBenchmark(first, initial)).toEqual([{ openTime: 0, equity: 1000 }, { openTime: day, equity: 1000 }]);
  const equity = buyAndHoldBenchmark([first, next], initial, { takerFee: 0.001, slippage: 0.001 });
  expect(equity[0].equity).toBeCloseTo(initial / 1.001 ** 2);
  expect(equity[1].equity).toBeCloseTo(1.25 * initial / 1.001 ** 2);
  expect(() => buyAndHoldBenchmark([first, next.slice(1)], initial, { takerFee: 0, slippage: 0 })).toThrow(RangeError);
});

it('includes first-day costs and measures Sharpe and drawdown from the full continuous path', () => {
  const { returns, totalReturn, sharpe, maxDrawdown } = measureDailyEquity([
    { openTime: 0, equity: 90 }, { openTime: day, equity: 108 }, { openTime: 2 * day, equity: 108 },
  ], 100);
  expect(returns[0].value).toBeCloseTo(-0.1);
  expect(returns[1].value).toBeCloseTo(0.2);
  expect(totalReturn).toBeCloseTo(0.08);
  expect(maxDrawdown).toBeCloseTo(0.1);
  expect(sharpe).toBeCloseTo(Math.sqrt(365) / 30 / Math.sqrt(7 / 300));
  expect(measureDailyEquity(cashBenchmark(tape([10, 10]), 100), 100).sharpe).toBeNull();
});

it('keeps planned durations and next-open alignment with reproducible random entries', () => {
  const candles = tape(Array<number>(30).fill(100));
  const options = { warmupCandles: 5, holdingBars: [1, 2, 3], seed: 42 };
  const sample = randomEntryBenchmark(candles, '1d', options);
  expect(randomEntryBenchmark(candles, '1d', options).schedule).toEqual(sample.schedule);
  expect(randomEntryBenchmark(candles, '1d', { ...options, seed: 41 }).schedule).not.toEqual(sample.schedule);
  expect(sample.schedule[0].entryTime).toBeGreaterThanOrEqual(5 * day);
  expect(sample.schedule.map(({ entryTime, exitTime }) => (exitTime - entryTime) / day).sort()).toEqual([1, 2, 3]);
  const result = runBacktest(sample.strategy, candles, {
    symbol: 'BTC/USDT', timeframe: '1d', initialCash: 1000,
    fees: { takerFee: 0.001, slippage: 0.0005, makerFee: 0 },
    positionFraction: 1, warmupCandles: 5,
    execution: { version: SPOT_EXECUTION_VERSION, profile: getRiskProfileSpec('conservative') },
  });
  expect(result.trades.map(({ entryTime, exitTime }) => ({ entryTime, exitTime }))).toEqual(sample.schedule);
  expect(result.finalEquity).toBeLessThan(1000);
});

it('resamples UTC months jointly and preserves the paired difference', () => {
  const observations = [
    { openTime: Date.UTC(2024, 0, 29), strategy: 0.03, benchmark: 0.02 },
    { openTime: Date.UTC(2024, 0, 30), strategy: 0.03, benchmark: 0.02 },
    { openTime: Date.UTC(2024, 1, 1), strategy: -0.02, benchmark: -0.03 },
  ];
  const options = { block: 'month' as const, seed: 12, repeats: 500 };
  const result = pairedBlockBootstrap(observations, options);
  expect(result).toEqual(pairedBlockBootstrap(observations, options));
  expect(result.blocks).toBe(2);
  expect(result.strategy.mean).toBeCloseTo(0.04 / 3);
  expect(result.strategy.lower).toBeCloseTo(-0.02);
  expect(result.strategy.upper).toBeCloseTo(0.03);
  for (const value of Object.values(result.difference)) expect(value).toBeCloseTo(0.01);
});

it('starts a new weekly block on UTC Monday and rejects insufficient blocks', () => {
  const sunday = { openTime: Date.UTC(2024, 5, 2), strategy: 0, benchmark: 0 };
  const monday = { ...sunday, openTime: sunday.openTime + day };
  const options = { block: 'week' as const, seed: 0, repeats: 10 };
  expect(pairedBlockBootstrap([sunday, monday], options).blocks).toBe(2);
  expect(() => pairedBlockBootstrap([sunday], options)).toThrow(RangeError);
});

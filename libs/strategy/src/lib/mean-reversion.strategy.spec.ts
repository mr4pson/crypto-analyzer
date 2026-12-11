import { MeanReversionStrategy } from './mean-reversion.strategy';
import { DEFAULT_SIDEWAYS_FILTER } from '@crypto-analyzer/core';

const strategy = new MeanReversionStrategy({ timeframe: '1h' });
const symbol = 'BTC/USDT';
const opens = [...Array<number>(19).fill(100), 90];
const tape = (closes: number[]) => closes.map((close, index) => ({
  openTime: index * 3_600_000, open: close, high: close, low: close, close, volume: 1,
}));

it('waits for the next closed candle to recover into the band below its mean', () => {
  expect(strategy.evaluateCandles(tape(opens), symbol)).toBeNull();
  expect(strategy.evaluateCandles(tape([...opens, 89]), symbol)).toBeNull();
  expect(strategy.evaluateCandles(tape([...opens, 96]), symbol)?.action).toBe('open_long');
  expect(strategy.evaluateCandles(tape([...opens, 102]), symbol)?.action).toBe('close_long');
});

it('exits at a fresh crossing of the mean and skips a sell when the account is flat', () => {
  const history = tape([...opens, 96, 102]);
  const context = { symbol, now: history[history.length - 1].openTime, equity: 1000, candles: () => history };
  expect(strategy.onCandle({ ...context, position: null })).toBeNull();
  expect(strategy.onCandle({
    ...context,
    position: { symbol, side: 'long', quantity: 1, entryPrice: 96, openedAt: context.now - 3_600_000 },
  })?.action).toBe('close_long');
  expect(strategy.evaluateCandles(tape([...opens, 96, 102, 103]), symbol)).toBeNull();
});

it('allows an entry only after a full, sideways trailing window', () => {
  const filtered = new MeanReversionStrategy({ timeframe: '1h', sidewaysFilter: true });
  const sideways = Array.from({ length: 148 }, (_, index) => index % 2 === 0 ? 98 : 100);
  const trending = Array.from({ length: 148 }, (_, index) => 65 + index * 0.23);
  expect(filtered.historyLength).toBe(169);
  expect(filtered.evaluateCandles(tape([...sideways, ...opens, 96]), symbol)?.action).toBe('open_long');
  expect(filtered.evaluateCandles(tape([...sideways.slice(1), ...opens, 96]), symbol)).toBeNull();
  expect(filtered.evaluateCandles(tape([...trending, ...opens, 96]), symbol)).toBeNull();
  expect(strategy.evaluateCandles(tape([...trending, ...opens, 96]), symbol)?.action).toBe('open_long');
});

it('evaluates the exit even when history for the entry filter is unavailable', () => {
  const filtered = new MeanReversionStrategy({ timeframe: '1h', sidewaysFilter: true });
  expect(filtered.evaluateCandles(tape([...opens, 96, 102]), symbol)?.action).toBe('close_long');
});

it('keeps legacy true equivalent to the reference settings and applies each custom limit', () => {
  const prefix = Array.from({ length: 148 }, (_, index) => index % 2 === 0 ? 98 : 100);
  const history = tape([...prefix, ...opens, 96]);
  const legacy = new MeanReversionStrategy({ timeframe: '1h', sidewaysFilter: true });
  const custom = (change: Partial<typeof DEFAULT_SIDEWAYS_FILTER>) =>
    new MeanReversionStrategy({ timeframe: '1h', sidewaysFilter: { ...DEFAULT_SIDEWAYS_FILTER, ...change } });
  expect(custom({}).evaluateCandles(history, symbol)).toEqual(legacy.evaluateCandles(history, symbol));
  expect(custom({ maxDrift: 0.015 }).evaluateCandles(history, symbol)).toBeNull();
  expect(custom({ maxEfficiency: 0.001 }).evaluateCandles(history, symbol)).toBeNull();
  expect(custom({ lookbackBars: 336 }).historyLength).toBe(337);
  expect(custom({ lookbackBars: 336 }).evaluateCandles(history, symbol)).toBeNull();
});

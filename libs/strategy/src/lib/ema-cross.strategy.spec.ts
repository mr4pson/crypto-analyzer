import type { Candle } from '@crypto-analyzer/core';
import { EmaCrossStrategy } from './ema-cross.strategy';
import type { MarketContext } from './strategy';

const candle = (i: number, close: number): Candle => ({
  openTime: i * 60_000,
  open: close,
  high: close,
  low: close,
  close,
  volume: 1,
});

const ctxFor = (
  closes: number[],
  position: MarketContext['position'] = null,
): MarketContext => {
  const all = closes.map((c, i) => candle(i, c));
  return {
    symbol: 'BTC/USDT',
    now: all[all.length - 1].openTime,
    candles: (_tf, count) => all.slice(-count),
    position,
    equity: 1000,
  };
};

describe('EmaCrossStrategy', () => {
  const strategy = new EmaCrossStrategy({ timeframe: '1m', fast: 2, slow: 4 });

  it('rejects fast >= slow', () => {
    expect(
      () => new EmaCrossStrategy({ timeframe: '1m', fast: 5, slow: 5 }),
    ).toThrow(RangeError);
  });

  it('returns null without enough data', () => {
    expect(strategy.onCandle(ctxFor([1, 2, 3]))).toBeNull();
  });

  it('opens long when fast crosses above slow', () => {
    const signal = strategy.onCandle(ctxFor([10, 9, 8, 7, 6, 7, 12]));
    expect(signal?.action).toBe('open_long');
  });

  it('closes long when fast crosses below slow', () => {
    const position = {
      symbol: 'BTC/USDT',
      side: 'long' as const,
      quantity: 1,
      entryPrice: 5,
      openedAt: 0,
    };
    const signal = strategy.onCandle(ctxFor([5, 6, 7, 8, 9, 8, 3], position));
    expect(signal?.action).toBe('close_long');
  });

  it('reports a downward crossing independently of the backtest position', () => {
    const ctx = ctxFor([5, 6, 7, 8, 9, 8, 3]);
    expect(strategy.evaluateCandles(ctx.candles('1m', 6), ctx.symbol)?.action).toBe('close_long');
    expect(strategy.onCandle(ctx)).toBeNull();
  });

  it('blocks a long crossover below SMA 50 while preserving the exit crossover', () => {
    const base = new EmaCrossStrategy({ timeframe: '1m', fast: 12, slow: 26 });
    const filtered = new EmaCrossStrategy({ ...base.params, marketRegimeFilter: true });
    const history = [...Array<number>(22).fill(200), ...Array<number>(27).fill(100)];
    const up = [...history, 101].map((close, index) => candle(index, close));
    const down = [...history, 99].map((close, index) => candle(index, close));
    expect(base.evaluateCandles(up, 'BTC/USDT')?.action).toBe('open_long');
    expect(filtered.evaluateDecision(up, 'BTC/USDT')).toMatchObject({ signal: null, reason: expect.stringContaining('Market regime') });
    expect(filtered.evaluateCandles(down, 'BTC/USDT')?.action).toBe('close_long');
  });

  it('derives the entry stop from the ATR window without changing the crossover', () => {
    const adaptive = new EmaCrossStrategy({ timeframe: '1m', fast: 12, slow: 26, atrStop: true });
    const history = Array.from({ length: 57 }, (_, index) => {
      const close = index === 56 ? 101 : 100;
      return { ...candle(index, close), high: close + 1, low: close - 1 };
    });
    expect(adaptive.evaluateCandles(history.slice(1), 'BTC/USDT')).toBeNull();
    expect(adaptive.evaluateCandles(history, 'BTC/USDT')).toMatchObject({ action: 'open_long', stopDistance: 4 });
  });
});

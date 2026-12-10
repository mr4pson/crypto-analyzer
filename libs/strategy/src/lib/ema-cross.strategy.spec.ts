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
});

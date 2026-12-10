import type { Candle } from '@crypto-analyzer/core';
import type { Strategy } from '@crypto-analyzer/strategy';
import { runBacktest } from './backtest';

const candles: Candle[] = [10, 10, 12, 12, 12].map((p, i) => ({
  openTime: i * 60_000,
  open: p,
  high: p,
  low: p,
  close: p,
  volume: 1,
}));

/** Buys after candle 0 closes, sells after candle 2 closes. */
const scripted: Strategy = {
  id: 'scripted',
  params: {},
  onCandle: (ctx) => {
    if (ctx.now === 0)
      return { symbol: ctx.symbol, action: 'open_long', reason: 't' };
    if (ctx.now === 2 * 60_000 && ctx.position)
      return { symbol: ctx.symbol, action: 'close_long', reason: 't' };
    return null;
  },
};

const base = {
  symbol: 'BTC/USDT',
  timeframe: '1m' as const,
  initialCash: 1000,
  positionFraction: 1,
};

describe('runBacktest', () => {
  it('fills at the next candle open without fees', () => {
    const r = runBacktest(scripted, candles, {
      ...base,
      fees: { makerFee: 0, takerFee: 0, slippage: 0 },
    });
    expect(r.trades).toHaveLength(1);
    expect(r.trades[0].entryPrice).toBe(10); // candle 1 open
    expect(r.trades[0].exitPrice).toBe(12); // candle 3 open
    expect(r.finalEquity).toBeCloseTo(1200);
    expect(r.metrics.tradeCount).toBe(1);
    expect(r.metrics.winRatePct).toBe(100);
    expect(r.metrics.expectancy).toBeCloseTo(200);
    expect(r.metrics.profitFactor).toBeNull();
    expect(r.metrics.sharpePerBar).toBeCloseTo(0.5);
  });

  it('fees reduce the result', () => {
    const free = runBacktest(scripted, candles, {
      ...base,
      fees: { makerFee: 0, takerFee: 0, slippage: 0 },
    });
    const paid = runBacktest(scripted, candles, {
      ...base,
      fees: { makerFee: 0.001, takerFee: 0.001, slippage: 0.0005 },
    });
    expect(paid.finalEquity).toBeLessThan(free.finalEquity);
  });

  it('calculates profit factor from closed trade profits and losses', () => {
    const history = [...candles, { ...candles[4], openTime: 5 * 60_000 }].map(
      (candle, index) => {
        const price = index >= 4 ? 10 : candle.close;
        return { ...candle, open: price, close: price };
      },
    );
    const everyOtherCandle: Strategy = {
      ...scripted,
      onCandle: (ctx) => ({
        symbol: ctx.symbol,
        action: ctx.position ? 'close_long' : 'open_long',
        reason: 'test',
      }),
    };
    const result = runBacktest(everyOtherCandle, history, {
      ...base,
      fees: { makerFee: 0, takerFee: 0, slippage: 0 },
    });
    expect(result.metrics.tradeCount).toBe(2);
    expect(result.metrics.winRatePct).toBe(50);
    expect(result.metrics.profitFactor).toBeCloseTo(1);
    expect(result.metrics.expectancy).toBeCloseTo(0);
  });

  it('provides only closed candles through the decision candle', () => {
    const strategy: Strategy = {
      ...scripted,
      onCandle: (ctx) => {
        const index = ctx.now / 60_000;
        expect(ctx.candles('1m', 2)).toEqual(
          candles.slice(Math.max(0, index - 1), index + 1),
        );
        return null;
      },
    };
    const result = runBacktest(strategy, candles, {
      ...base,
      fees: { makerFee: 0, takerFee: 0, slippage: 0 },
    });
    expect(result.metrics).toEqual({
      tradeCount: 0,
      winRatePct: null,
      profitFactor: null,
      expectancy: null,
      sharpePerBar: null,
    });
  });
});

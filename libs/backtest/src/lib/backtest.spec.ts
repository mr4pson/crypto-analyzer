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
});

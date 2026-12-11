import { getRiskProfileSpec, PAPER_SPOT_FEES, SPOT_EXECUTION_VERSION, type Candle } from '@crypto-analyzer/core';
import { MeanReversionStrategy, type Strategy } from '@crypto-analyzer/strategy';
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

describe('spot-v1 execution', () => {
  const start = Date.UTC(2026, 11, 10, 23, 54);
  const tape = (gapPrice: number) => [100, 100, gapPrice, 100, 100, 100, 100, 101].map((open, index) => ({
    openTime: start + index * 60_000, open, high: open, low: open, close: open, volume: 1,
  }));
  const entries: Strategy = {
    id: 'repeated-entry',
    params: {},
    onCandle: ({ symbol, position, now }) => ({
      symbol, action: position && now !== start + 60_000 ? 'close_long' : 'open_long', reason: 'test',
    }),
  };
  const config = (maxDrawdownPct: number) => ({
    ...base,
    fees: PAPER_SPOT_FEES,
    execution: { version: SPOT_EXECUTION_VERSION, profile: getRiskProfileSpec('conservative', maxDrawdownPct) },
  });

  it('fills a gap stop, blocks entries on that UTC day and resumes after midnight', () => {
    const result = runBacktest(entries, tape(87), config(5));
    expect(result.fillCount).toBe(4);
    expect(result.rejections).toMatchObject({ daily_loss_limit: 3, position_stopped: 1 });
    expect(result.trades[0]).toMatchObject({ exitTime: start + 120_000, exitPrice: 86.9565, exitReason: 'stop_loss' });
    expect(result.trades[1]).toMatchObject({ entryTime: start + 360_000, exitReason: 'signal' });
  });

  it('keeps blocking entries after the UTC day rolls over when drawdown alone exceeds the limit', () => {
    const result = runBacktest(entries, tape(94), config(1));
    expect(result.fillCount).toBe(2);
    expect(result.rejections).toMatchObject({ drawdown_limit: 5 });
    expect(result.rejections?.daily_loss_limit).toBeUndefined();
    expect(result.finalEquity).toBeCloseTo(1000 + result.trades[0].pnl, 10);
  });

  it('keeps the sideways entry decision when the next candle closes far outside the range', () => {
    const model = new MeanReversionStrategy({ timeframe: '1m', sidewaysFilter: true });
    const closes = [...Array.from({ length: 148 }, (_, index) => index % 2 ? 100 : 98),
      ...Array<number>(19).fill(100), 90, 96];
    const history = closes.map((close, index) => ({
      openTime: index * 60_000, open: close, high: close, low: close, close, volume: 1,
    }));
    const entryTime = history.length * 60_000;
    const results = [96, 150].map((close) => runBacktest(model, [
      ...history, { openTime: entryTime, open: 96, high: close, low: 90, close, volume: 1 },
    ], { ...config(5), warmupCandles: 169 }));
    expect(results[0].trades).toHaveLength(1);
    expect(results[0].trades[0]).toMatchObject({ entryTime, exitTime: entryTime, exitReason: 'stop_loss' });
    expect(results[1].trades).toEqual(results[0].trades);
  });
});

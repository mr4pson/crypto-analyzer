import { BadRequestException } from '@nestjs/common';
import type { Candle, Timeframe } from '@crypto-analyzer/core';
import type { CandleRepository, SymbolRepository } from '@crypto-analyzer/data-access';
import { CandlesController, MAX_CHART_CANDLES } from './candles.controller';

const MIN = 60_000;
const candle = (i: number): Candle => ({ openTime: i * MIN, open: 1, high: 2, low: 0.5, close: 1.5, volume: 1 });

function setup(known = true) {
  const calls: { method: string; args: unknown[] }[] = [];
  const symbols = {
    findId: async (...args: unknown[]) => {
      calls.push({ method: 'findId', args });
      return known ? 7 : undefined;
    },
  } as unknown as SymbolRepository;
  const candles = {
    range: async (...args: unknown[]) => {
      calls.push({ method: 'range', args });
      return [candle(0), candle(1)];
    },
    streamRange: async function* (...args: unknown[]) {
      calls.push({ method: 'streamRange', args });
      for (let i = 0; i < 10; i++) yield candle(i);
    },
  } as unknown as CandleRepository;
  return { controller: new CandlesController(symbols, candles, { EXCHANGE: 'okx' }), calls };
}

describe('CandlesController', () => {
  it('reads stored candles for the default exchange', async () => {
    const { controller, calls } = setup();
    const result = await controller.list({ symbol: 'BTC/USDT', timeframe: '1m', from: '0', to: '600000' });
    expect(result.candles).toHaveLength(2);
    expect(calls[0]).toEqual({ method: 'findId', args: ['okx', 'BTC/USDT'] });
    expect(calls[1]).toEqual({ method: 'range', args: [7, '1m', 0, 600000] });
  });

  it('uses an explicit exchange', async () => {
    const { controller, calls } = setup();
    await controller.list({ exchange: 'kraken', symbol: 'BTC/USD', timeframe: '5m', from: '0', to: '1000' });
    expect(calls[0].args).toEqual(['kraken', 'BTC/USD']);
  });

  it('returns an empty list for an unknown market instead of creating it', async () => {
    const { controller, calls } = setup(false);
    const result = await controller.list({ symbol: 'NOPE/USDT', timeframe: '1m', from: '0', to: '1000' });
    expect(result).toEqual({ candles: [] });
    expect(calls).toHaveLength(1);
  });

  it('aggregates 1m candles into the requested timeframe', async () => {
    const { controller, calls } = setup();
    const result = await controller.list({
      symbol: 'BTC/USDT',
      timeframe: '5m',
      aggregateFrom: '1m',
      from: '0',
      to: String(10 * MIN),
    });
    expect(calls[1].method).toBe('streamRange');
    expect(result.candles.map((c) => c.openTime / MIN)).toEqual([0, 5]);
  });

  it.each<[string, Record<string, string>]>([
    ['inverted range', { symbol: 'X', timeframe: '1m', from: '10', to: '5' }],
    ['unknown timeframe', { symbol: 'X', timeframe: '2m', from: '0', to: '5' }],
    ['missing symbol', { timeframe: '1m', from: '0', to: '5' }],
    ['unknown field', { symbol: 'X', timeframe: '1m', from: '0', to: '5', extra: '1' }],
    ['too many candles', { symbol: 'X', timeframe: '1m', from: '0', to: String((MAX_CHART_CANDLES + 1) * MIN) }],
    ['aggregating into 1m', { symbol: 'X', timeframe: '1m', aggregateFrom: '1m', from: '0', to: '5' }],
  ])('rejects %s', async (_name, query) => {
    const { controller } = setup();
    await expect(controller.list(query)).rejects.toBeInstanceOf(BadRequestException);
  });

  it('accepts exactly the maximum number of candles', async () => {
    const { controller } = setup();
    const timeframe: Timeframe = '1m';
    await expect(
      controller.list({ symbol: 'X', timeframe, from: '0', to: String(MAX_CHART_CANDLES * MIN) }),
    ).resolves.toBeDefined();
  });
});

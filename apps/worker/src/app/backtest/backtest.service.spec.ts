import type { Candle } from '@crypto-analyzer/core';
import type {
  CandleRepository,
  SymbolRepository,
} from '@crypto-analyzer/data-access';
import { BacktestService, type BacktestRequest } from './backtest.service';

const minute = 60_000;
const request: BacktestRequest = {
  exchange: 'okx',
  symbol: 'BTC/USDT',
  timeframe: '1m',
  from: minute,
  to: 8 * minute,
  strategy: { id: 'ema-cross', fast: 1, slow: 2 },
  initialCash: 1_000,
  positionFraction: 1,
  fees: { makerFee: 0, takerFee: 0.001, slippage: 0.0005 },
};

function setup(minutes: number[]) {
  const rows: Candle[] = minutes.map((index) => ({
    openTime: index * minute,
    open: 10,
    high: 10,
    low: 10,
    close: 10,
    volume: 1,
  }));
  const symbols = { findId: vi.fn().mockResolvedValue(7) };
  const candles = { range: vi.fn().mockResolvedValue(rows) };
  const service = new BacktestService(
    symbols as unknown as SymbolRepository,
    candles as unknown as CandleRepository,
  );
  return { service, symbols, candles };
}

describe('BacktestService', () => {
  it('runs against the requested stored candle range', async () => {
    const { service, symbols, candles } = setup([1, 2, 3, 4, 5, 6, 7]);
    const result = await service.run(request);
    expect(symbols.findId).toHaveBeenCalledWith('okx', 'BTC/USDT');
    expect(candles.range).toHaveBeenCalledWith(7, '1m', minute, 8 * minute);
    expect(result.candleCount).toBe(7);
    expect(result.finalEquity).toBe(1_000);
  });

  it.each([
    { missing: 'start', minutes: [2, 3, 4, 5, 6, 7] },
    { missing: 'middle', minutes: [1, 2, 3, 5, 6, 7] },
    { missing: 'end', minutes: [1, 2, 3, 4, 5, 6] },
  ])('rejects candles missing from the $missing', async ({ minutes }) => {
    const { service } = setup(minutes);
    await expect(service.run(request)).rejects.toThrow(/incomplete/);
  });
});

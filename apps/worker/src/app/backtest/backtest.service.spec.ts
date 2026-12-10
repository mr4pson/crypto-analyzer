import type { Candle } from '@crypto-analyzer/core';
import type {
  BacktestRunRepository,
  CandleRepository,
  SymbolRepository,
} from '@crypto-analyzer/data-access';
import { BacktestService, type BacktestRequest } from './backtest.service';

const minute = 60_000;
const saved = { runId: '14873f30-bc15-4cd2-989a-0a43cb6dd41a', createdAt: 100 };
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
  const runs = {
    save: vi.fn().mockResolvedValue(saved),
    findById: vi.fn().mockResolvedValue(undefined),
  };
  const service = new BacktestService(
    symbols as unknown as SymbolRepository,
    candles as unknown as CandleRepository,
    runs as unknown as BacktestRunRepository,
  );
  return { service, symbols, candles, runs };
}

describe('BacktestService', () => {
  it('runs against the requested stored candle range', async () => {
    const { service, symbols, candles, runs } = setup([1, 2, 3, 4, 5, 6, 7]);
    const result = await service.run(request);
    expect(symbols.findId).toHaveBeenCalledWith('okx', 'BTC/USDT');
    expect(candles.range).toHaveBeenCalledWith(7, '1m', minute, 8 * minute);
    expect(result.candleCount).toBe(7);
    expect(result.finalEquity).toBe(1_000);
    const { runId, createdAt, ...record } = result;
    expect({ runId, createdAt }).toEqual(saved);
    expect(runs.save).toHaveBeenCalledWith(7, record);
  });

  it.each([
    { missing: 'start', minutes: [2, 3, 4, 5, 6, 7] },
    { missing: 'middle', minutes: [1, 2, 3, 5, 6, 7] },
    { missing: 'end', minutes: [1, 2, 3, 4, 5, 6] },
  ])('rejects candles missing from the $missing', async ({ minutes }) => {
    const { service, runs } = setup(minutes);
    await expect(service.run(request)).rejects.toThrow(/incomplete/);
    expect(runs.save).not.toHaveBeenCalled();
  });

  it('returns the stored result by run ID', async () => {
    const { service, runs, candles } = setup([]);
    const result = { parameters: request, trades: [] };
    runs.findById.mockResolvedValueOnce({ ...saved, result });
    await expect(service.get(saved.runId)).resolves.toEqual({
      ...result,
      ...saved,
    });
    expect(runs.findById).toHaveBeenCalledWith(saved.runId);
    expect(candles.range).not.toHaveBeenCalled();
  });

  it('returns not found for an unknown run ID', async () => {
    const { service } = setup([]);
    await expect(service.get(saved.runId)).rejects.toMatchObject({ status: 404 });
  });
});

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

function setup(minutes: number[], backtestRequest = request) {
  const rows: Candle[] = minutes.map((index) => ({
    openTime: index * minute,
    open: 10,
    high: 10,
    low: 10,
    close: 10,
    volume: 1,
  }));
  const symbols = { findId: vi.fn().mockResolvedValue(7) };
  const candles = {
    range: vi.fn().mockResolvedValue(rows),
    streamRange: vi.fn(async function* () {
      yield* rows;
    }),
  };
  const runs = {
    create: vi.fn().mockResolvedValue({ ...saved, status: 'queued' }),
    findById: vi.fn().mockResolvedValue({
      ...saved,
      symbolId: 7,
      status: 'queued',
      request: backtestRequest,
      result: null,
      error: null,
    }),
    findView: vi.fn().mockResolvedValue(undefined),
    markRunning: vi.fn().mockResolvedValue(undefined),
    complete: vi.fn().mockResolvedValue(undefined),
    fail: vi.fn().mockResolvedValue(undefined),
  };
  const service = new BacktestService(
    symbols as unknown as SymbolRepository,
    candles as unknown as CandleRepository,
    runs as unknown as BacktestRunRepository,
  );
  return { service, symbols, candles, runs };
}

describe('BacktestService', () => {
  it('accepts a run before reading any candles', async () => {
    const { service, symbols, candles, runs } = setup([1, 2, 3, 4, 5, 6, 7]);
    await expect(service.enqueue(request)).resolves.toEqual({
      ...saved,
      status: 'queued',
    });
    expect(symbols.findId).toHaveBeenCalledWith('okx', 'BTC/USDT');
    expect(runs.create).toHaveBeenCalledWith(7, request);
    expect(candles.range).not.toHaveBeenCalled();
  });

  it('processes the stored request and records its result', async () => {
    const { service, candles, runs } = setup([1, 2, 3, 4, 5, 6, 7]);
    await service.process(saved.runId);
    expect(runs.markRunning).toHaveBeenCalledWith(saved.runId);
    expect(candles.range).toHaveBeenCalledWith(7, '1m', minute, 8 * minute);
    expect(runs.complete).toHaveBeenCalledWith(
      saved.runId,
      expect.objectContaining({ candleCount: 7, finalEquity: 1_000 }),
    );
  });

  it('streams minute candles and backtests the requested target timeframe', async () => {
    const aggregateRequest: BacktestRequest = {
      ...request,
      from: 0,
      to: 20 * minute,
      timeframe: '5m',
      aggregateFrom: '1m',
    };
    const minutes = Array.from({ length: 20 }, (_, index) => index);
    const { service, candles, runs } = setup(minutes, aggregateRequest);
    await service.process(saved.runId);
    expect(candles.streamRange).toHaveBeenCalledWith(7, '1m', 0, 20 * minute);
    expect(candles.range).not.toHaveBeenCalled();
    expect(runs.complete).toHaveBeenCalledWith(
      saved.runId,
      expect.objectContaining({
        parameters: aggregateRequest,
        candleCount: 4,
        firstOpenTime: 0,
        lastOpenTime: 15 * minute,
      }),
    );
  });

  it('fails an aggregated run with a missing source candle', async () => {
    const { service, runs } = setup(
      Array.from({ length: 25 }, (_, index) => index).filter(
        (index) => index !== 7,
      ),
      { ...request, from: 0, to: 25 * minute, timeframe: '5m', aggregateFrom: '1m' },
    );
    await service.process(saved.runId);
    expect(runs.fail).toHaveBeenCalledWith(
      saved.runId,
      expect.stringContaining('Minute candle history is incomplete'),
    );
    expect(runs.complete).not.toHaveBeenCalled();
  });

  it.each([
    { missing: 'start', minutes: [2, 3, 4, 5, 6, 7] },
    { missing: 'middle', minutes: [1, 2, 3, 5, 6, 7] },
    { missing: 'end', minutes: [1, 2, 3, 4, 5, 6] },
  ])('rejects candles missing from the $missing', async ({ minutes }) => {
    const { service, runs } = setup(minutes);
    await service.process(saved.runId);
    expect(runs.fail).toHaveBeenCalledWith(
      saved.runId,
      expect.stringContaining('incomplete'),
    );
    expect(runs.complete).not.toHaveBeenCalled();
  });

  it('returns the stored result by run ID', async () => {
    const { service, runs, candles } = setup([]);
    const result = { parameters: request, trades: [] };
    runs.findView.mockResolvedValueOnce({
      ...saved,
      status: 'completed',
      ...result,
    });
    await expect(service.get(saved.runId)).resolves.toEqual({
      ...result,
      ...saved,
      status: 'completed',
    });
    expect(runs.findView).toHaveBeenCalledWith(saved.runId);
    expect(candles.range).not.toHaveBeenCalled();
  });

  it('returns not found for an unknown run ID', async () => {
    const { service } = setup([]);
    await expect(service.get(saved.runId)).rejects.toMatchObject({ status: 404 });
  });

  it('skips completed runs if the queue delivers them again', async () => {
    const { service, runs, candles } = setup([]);
    runs.findById.mockResolvedValueOnce({ ...saved, status: 'completed' });
    await service.process(saved.runId);
    expect(candles.range).not.toHaveBeenCalled();
    expect(runs.markRunning).not.toHaveBeenCalled();
  });

  it('propagates storage errors for BullMQ to retry', async () => {
    const { service, candles, runs } = setup([]);
    candles.range.mockRejectedValueOnce(new Error('DB unavailable'));
    await expect(service.process(saved.runId)).rejects.toThrow('DB unavailable');
    expect(runs.fail).not.toHaveBeenCalled();
  });
});

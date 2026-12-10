import type { Candle, Timeframe } from '@crypto-analyzer/core';
import type {
  CandleRepository,
  SymbolRepository,
} from '@crypto-analyzer/data-access';
import {
  BackfillService,
  type BackfillJob,
  type HistoryPagesSource,
} from './backfill.service';

const MIN = 60_000;
const candle = (i: number): Candle => ({
  openTime: i * MIN,
  open: 1,
  high: 1,
  low: 1,
  close: 1,
  volume: 1,
});

function setup(latest: number | null) {
  const upserts: Candle[][] = [];
  const requested: { from: number; to: number }[] = [];
  const source: HistoryPagesSource = {
    async *historyPages(_s: string, _tf: Timeframe, from: number, to: number) {
      requested.push({ from, to });
      yield [candle(from / MIN), candle(from / MIN + 1)];
      yield [candle(from / MIN + 2)];
    },
  };
  const symbols = { ensure: async () => 7 } as unknown as SymbolRepository;
  const candles = {
    latestOpenTime: async () => latest,
    upsertMany: async (_id: number, _tf: Timeframe, c: Candle[]) => {
      upserts.push(c);
      return c.length;
    },
  } as unknown as CandleRepository;
  const svc = new BackfillService(source, 'binance', symbols, candles);
  const job = (from: number): BackfillJob => ({
    id: 1,
    request: {
      symbol: 'BTC/USDT',
      timeframe: '1m',
      from,
      to: 1000 * MIN,
      exchange: 'binance',
    },
    status: 'running',
    inserted: 0,
    resumedFrom: from,
    startedAt: '',
  });
  return { svc, job, upserts, requested };
}

describe('BackfillService', () => {
  it('starts from the requested time on an empty table and stores every page', async () => {
    const { svc, job, upserts, requested } = setup(null);
    const j = job(10 * MIN);
    await svc.run(j);
    expect(requested[0].from).toBe(10 * MIN);
    expect(upserts).toHaveLength(2);
    expect(j.inserted).toBe(3);
    expect(j.status).toBe('done');
  });

  it('resumes right after the newest stored candle', async () => {
    const { svc, job, requested } = setup(50 * MIN);
    const j = job(10 * MIN);
    await svc.run(j);
    expect(requested[0].from).toBe(51 * MIN);
    expect(j.resumedFrom).toBe(51 * MIN);
  });

  it('never goes before the requested start even if data exists earlier', async () => {
    const { svc, job, requested } = setup(5 * MIN);
    await svc.run(job(100 * MIN));
    expect(requested[0].from).toBe(100 * MIN);
  });

  it('refuses to run the same (symbol, timeframe) twice at once', async () => {
    const { svc } = setup(null);
    svc.start({ symbol: 'BTC/USDT', timeframe: '1m', from: 0, to: 10 * MIN });
    expect(() =>
      svc.start({ symbol: 'BTC/USDT', timeframe: '1m', from: 0 }),
    ).toThrow(/already running/);
  });
});

import type { Candle } from '@crypto-analyzer/core';
import { paginateCandles, type FetchPage } from './paginate';

const MIN = 60_000;
const candle = (t: number): Candle => ({
  openTime: t,
  open: 1,
  high: 1,
  low: 1,
  close: 1,
  volume: 1,
});

/** Fake exchange holding `count` consecutive 1m candles starting at t=0. */
const fakeExchange = (count: number): { fetch: FetchPage; calls: number[] } => {
  const calls: number[] = [];
  const fetch: FetchPage = async (since, limit) => {
    calls.push(since);
    const first = Math.ceil(since / MIN);
    const out: Candle[] = [];
    for (let i = first; i < count && out.length < limit; i++)
      out.push(candle(i * MIN));
    return out;
  };
  return { fetch, calls };
};

async function collect(gen: AsyncGenerator<Candle[]>): Promise<Candle[]> {
  const all: Candle[] = [];
  for await (const page of gen) all.push(...page);
  return all;
}

describe('paginateCandles', () => {
  it('downloads everything across several pages without gaps or duplicates', async () => {
    const { fetch, calls } = fakeExchange(2500);
    const all = await collect(
      paginateCandles(fetch, 0, 2500 * MIN, MIN, {
        limit: 1000,
        now: 10_000 * MIN,
      }),
    );
    expect(all).toHaveLength(2500);
    expect(all.map((c) => c.openTime)).toEqual(
      Array.from({ length: 2500 }, (_, i) => i * MIN),
    );
    expect(calls.length).toBeGreaterThanOrEqual(3);
  });

  it('respects the exclusive upper bound', async () => {
    const { fetch } = fakeExchange(100);
    const all = await collect(
      paginateCandles(fetch, 10 * MIN, 20 * MIN, MIN, { now: 1000 * MIN }),
    );
    expect(all.map((c) => c.openTime / MIN)).toEqual([
      10, 11, 12, 13, 14, 15, 16, 17, 18, 19,
    ]);
  });

  it('drops the candle that has not closed yet', async () => {
    const { fetch } = fakeExchange(100);
    // now is in the middle of candle #5 => candles 0..4 are closed
    const all = await collect(
      paginateCandles(fetch, 0, 100 * MIN, MIN, { now: 5 * MIN + 30_000 }),
    );
    expect(all.map((c) => c.openTime / MIN)).toEqual([0, 1, 2, 3, 4]);
  });

  it('stops when the exchange returns nothing', async () => {
    const fetch: FetchPage = async () => [];
    expect(
      await collect(
        paginateCandles(fetch, 0, 10 * MIN, MIN, { now: 100 * MIN }),
      ),
    ).toEqual([]);
  });

  it('does not loop forever if the exchange makes no progress', async () => {
    let calls = 0;
    const fetch: FetchPage = async () => {
      calls++;
      return [candle(0)];
    };
    await collect(
      paginateCandles(fetch, 5 * MIN, 50 * MIN, MIN, { now: 100 * MIN }),
    );
    expect(calls).toBe(1);
  });
});

import {
  CcxtMarketData,
  createPublicExchange,
  type OhlcvSource,
} from './ccxt-market-data';

const MIN = 60_000;
const row = (i: number) => [i * MIN, 1, 2, 0.5, 1.5, 10];

describe('CcxtMarketData', () => {
  it('maps OHLCV rows to candles and requests the right pairs', async () => {
    const calls: unknown[][] = [];
    const source: OhlcvSource = {
      fetchOHLCV: async (...args) => {
        calls.push(args);
        return args[2] === 0 ? [row(0), row(1)] : [];
      },
    };
    const md = new CcxtMarketData(source, { now: () => 100 * MIN });
    const candles = await md.history('BTC/USDT', '1m', 0, 10 * MIN);
    expect(candles).toEqual([
      { openTime: 0, open: 1, high: 2, low: 0.5, close: 1.5, volume: 10 },
      { openTime: MIN, open: 1, high: 2, low: 0.5, close: 1.5, volume: 10 },
    ]);
    expect(calls[0].slice(0, 3)).toEqual(['BTC/USDT', '1m', 0]);
  });

  it('subscribeCandles emits only newly closed candles after the first poll', async () => {
    vi.useFakeTimers();
    let now = 10 * MIN + 5_000; // candle 9 is the latest closed
    const source: OhlcvSource = {
      fetchOHLCV: async () => {
        const out = [];
        for (let i = 5; i <= Math.floor(now / MIN); i++) out.push(row(i)); // last one may be still open
        return out;
      },
    };
    const md = new CcxtMarketData(source, {
      now: () => now,
      pollIntervalMs: 1000,
    });
    const got: number[] = [];
    const stop = md.subscribeCandles('BTC/USDT', '1m', (c) =>
      got.push(c.openTime / MIN),
    );

    await vi.advanceTimersByTimeAsync(0);
    expect(got).toEqual([]); // history is not replayed

    now = 11 * MIN + 5_000; // candle 10 closed
    await vi.advanceTimersByTimeAsync(1000);
    expect(got).toEqual([10]);

    await vi.advanceTimersByTimeAsync(1000); // nothing new
    expect(got).toEqual([10]);

    stop();
    now = 12 * MIN + 5_000;
    await vi.advanceTimersByTimeAsync(5000);
    expect(got).toEqual([10]);
    vi.useRealTimers();
  });
});

describe('createPublicExchange', () => {
  it('creates known exchanges without network access', () => {
    for (const id of ['okx', 'binance', 'kraken']) {
      expect(typeof createPublicExchange(id).fetchOHLCV).toBe('function');
    }
  });

  it('rejects unknown exchange ids', () => {
    expect(() => createPublicExchange('nope-exchange')).toThrow(
      /Unknown exchange/,
    );
  });
});

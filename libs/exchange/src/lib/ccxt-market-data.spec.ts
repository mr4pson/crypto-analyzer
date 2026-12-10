import {
  CcxtMarketData,
  createPublicExchange,
  type OhlcvSource,
} from './ccxt-market-data';

const MIN = 60_000;
const row = (i: number) => [i * MIN, 1, 2, 0.5, 1.5, 10];

describe('CcxtMarketData', () => {
  afterEach(() => vi.useRealTimers());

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
  });

  it('replays from the saved cursor and retries an unacknowledged write', async () => {
    vi.useFakeTimers();
    let now = 11 * MIN + 5_000;
    let rejectWrite = true;
    const md = new CcxtMarketData(
      {
        async fetchOHLCV(_symbol, _timeframe, since = 0, limit = 3) {
          return Array.from({ length: Math.floor(now / MIN) + 1 }, (_, i) =>
            row(i),
          )
            .filter(([openTime]) => openTime >= since)
            .slice(0, limit);
        },
      },
      { now: () => now, pageSize: 3, pollIntervalMs: 1_000 },
    );
    const stored: number[] = [];
    const onError = vi.fn();
    const stop = md.subscribeCandles(
      'BTC/USDT',
      '1m',
      async (candle) => {
        const index = candle.openTime / MIN;
        if (index === 5 && rejectWrite) throw new Error('database unavailable');
        stored.push(index);
      },
      { from: 2 * MIN, onError },
    );

    await vi.advanceTimersByTimeAsync(0);
    expect(stored).toEqual([2, 3, 4]);
    expect(onError).toHaveBeenCalledWith(
      expect.objectContaining({ message: 'database unavailable' }),
    );
    rejectWrite = false;
    now = 15 * MIN + 5_000;
    await vi.advanceTimersByTimeAsync(1_000);
    expect(stored).toEqual(Array.from({ length: 13 }, (_, i) => i + 2));
    stop();
  });

  it('stops delivery after the in-flight listener completes', async () => {
    vi.useFakeTimers();
    let resume!: () => void;
    const pending = new Promise<void>((resolve) => {
      resume = resolve;
    });
    const md = new CcxtMarketData(
      { fetchOHLCV: async () => [row(3), row(4), row(5)] },
      { now: () => 6 * MIN, pollIntervalMs: 1_000 },
    );
    const listener = vi.fn().mockReturnValue(pending);
    const stop = md.subscribeCandles('BTC/USDT', '1m', listener, { from: 3 * MIN });
    await vi.advanceTimersByTimeAsync(1_000);
    expect(listener).toHaveBeenCalledTimes(1);
    stop();
    resume();
    await vi.advanceTimersByTimeAsync(5_000);
    expect(listener).toHaveBeenCalledTimes(1);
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

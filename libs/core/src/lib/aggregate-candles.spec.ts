import { aggregateCandles } from './aggregate-candles';
import type { Candle } from './candle';

const minute = 60_000;
const midnight = Date.UTC(2026, 11, 11);

function candle(index: number): Candle {
  return {
    openTime: midnight + index * minute,
    open: 100 + index,
    high: 105 + index,
    low: 95 + index,
    close: 102 + index,
    volume: index + 1,
  };
}

describe('aggregateCandles', () => {
  it('aggregates OHLCV on UTC boundaries across midnight', async () => {
    const input = Array.from({ length: 10 }, (_, index) => ({
      ...candle(index - 5),
      volume: index + 1,
    }));
    const original = structuredClone(input);
    expect(await aggregateCandles(input, '1m', '5m')).toEqual([
      {
        openTime: midnight - 5 * minute,
        open: 95,
        high: 104,
        low: 90,
        close: 101,
        volume: 15,
      },
      {
        openTime: midnight,
        open: 100,
        high: 109,
        low: 95,
        close: 106,
        volume: 40,
      },
    ]);
    expect(input).toEqual(original);
  });

  it('drops partial leading, missing, and trailing buckets', async () => {
    const input = [
      1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 14, 15, 16, 17, 18,
    ].map(candle);
    const result = await aggregateCandles(input, '1m', '5m');
    expect(result.map(({ openTime }) => openTime)).toEqual([
      midnight + 5 * minute,
    ]);
  });

  it('emits only complete hourly candles from an async source', async () => {
    async function* minutes() {
      for (let index = 0; index < 61; index++) yield candle(index);
    }
    const result = await aggregateCandles(minutes(), '1m', '1h');
    expect(result).toEqual([
      {
        openTime: midnight,
        open: 100,
        high: 164,
        low: 95,
        close: 161,
        volume: 1830,
      },
    ]);
  });

  it('rejects incompatible timeframes and duplicate source candles', async () => {
    await expect(aggregateCandles([], '5m', '1m')).rejects.toThrow(RangeError);
    await expect(
      aggregateCandles([candle(0), candle(0)], '1m', '5m'),
    ).rejects.toThrow(/ascending/);
  });
});

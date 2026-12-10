import type { Candle } from './candle';
import { timeframeToMs, type Timeframe } from './timeframe';

/** Aggregates closed, ascending candles into complete UTC-aligned buckets. */
export async function aggregateCandles(
  candles: Iterable<Candle> | AsyncIterable<Candle>,
  source: Timeframe,
  target: Timeframe,
): Promise<Candle[]> {
  const sourceStep = timeframeToMs(source);
  const targetStep = timeframeToMs(target);
  if (targetStep <= sourceStep || targetStep % sourceStep !== 0) {
    throw new RangeError('Target timeframe must be a larger multiple of source');
  }

  const result: Candle[] = [];
  let bucket: Candle | undefined;
  let previousOpen = -Infinity;
  for await (const candle of candles) {
    if (candle.openTime <= previousOpen) {
      throw new RangeError('Source candles must be in strictly ascending order');
    }

    if (candle.openTime % targetStep === 0) {
      bucket = { ...candle };
    } else if (bucket && candle.openTime === previousOpen + sourceStep) {
      bucket.high = Math.max(bucket.high, candle.high);
      bucket.low = Math.min(bucket.low, candle.low);
      bucket.close = candle.close;
      bucket.volume += candle.volume;
    } else {
      bucket = undefined;
    }

    const closeTime = candle.openTime + sourceStep;
    if (bucket && closeTime === bucket.openTime + targetStep) {
      result.push(bucket);
      bucket = undefined;
    }
    previousOpen = candle.openTime;
  }
  return result;
}

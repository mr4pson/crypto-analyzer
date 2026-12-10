/**
 * Exponential moving average seeded with the SMA of the first period values.
 * The first (period - 1) values are NaN.
 */
export function ema(values: readonly number[], period: number): number[] {
  if (!Number.isInteger(period) || period < 1) {
    throw new RangeError('period must be a positive integer');
  }
  const out: number[] = new Array(values.length).fill(NaN);
  if (values.length < period) return out;
  const k = 2 / (period + 1);
  let seed = 0;
  for (let i = 0; i < period; i++) seed += values[i];
  let prev = seed / period;
  out[period - 1] = prev;
  for (let i = period; i < values.length; i++) {
    prev = values[i] * k + prev * (1 - k);
    out[i] = prev;
  }
  return out;
}

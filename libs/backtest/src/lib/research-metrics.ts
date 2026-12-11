import type { EquityPoint } from './research-benchmarks';

export function measureDailyEquity(
  equity: readonly EquityPoint[],
  initialCash: number,
): {
  returns: { openTime: number; value: number }[];
  totalReturn: number;
  maxDrawdown: number;
  sharpe: number | null;
} {
  if (!equity.length || !Number.isFinite(initialCash) || initialCash <= 0) {
    throw new RangeError('daily metrics require equity points and positive initial cash');
  }
  let previous = initialCash;
  let peak = initialCash;
  let maxDrawdown = 0;
  let lastTime: number | undefined;
  const returns = equity.map(({ openTime, equity: value }) => {
    if (!Number.isSafeInteger(openTime) || openTime % 86_400_000 !== 0
      || (lastTime !== undefined && openTime - lastTime !== 86_400_000)
      || !Number.isFinite(value) || value <= 0) {
      throw new RangeError('daily metrics require positive equity on consecutive UTC days');
    }
    lastTime = openTime;
    const change = value / previous - 1;
    previous = value;
    peak = Math.max(peak, value);
    maxDrawdown = Math.max(maxDrawdown, 1 - value / peak);
    return { openTime, value: change };
  });
  const mean = returns.reduce((sum, { value }) => sum + value, 0) / returns.length;
  const squares = returns.reduce((sum, { value }) => sum + (value - mean) ** 2, 0);
  const sharpe = squares > 0 ? Math.sqrt(365 * (returns.length - 1)) * mean / Math.sqrt(squares) : null;
  return { returns, totalReturn: previous / initialCash - 1, maxDrawdown, sharpe };
}

import type { H1Day, H1Rebalance } from './h1-portfolio';
import { seededRandom } from './research-random';

export const H5_MARKETS = ['BTC-USD', 'ETH-USD'] as const;

interface VolatilitySettings {
  lookbackDays: number;
  targetAnnualVol: number;
}

export const H5_SETTINGS: readonly VolatilitySettings[] = [
  { lookbackDays: 30, targetAnnualVol: 0.35 },
  { lookbackDays: 15, targetAnnualVol: 0.35 },
  { lookbackDays: 60, targetAnnualVol: 0.35 },
  { lookbackDays: 30, targetAnnualVol: 0.25 },
  { lookbackDays: 30, targetAnnualVol: 0.45 },
];

export function equalH5Weights(openTime: number, gross: number): H1Rebalance {
  return { openTime, basket: H5_MARKETS, weights: new Map(H5_MARKETS.map((symbol) => [symbol, gross / 2])) };
}

export function h5Schedule(
  days: readonly H1Day[], from: number, settings: VolatilitySettings,
): H1Rebalance[] {
  const schedule: H1Rebalance[] = [];
  for (const [index, { openTime }] of days.entries()) {
    if (openTime < from || new Date(openTime).getUTCDate() !== 1) continue;
    const start = index - settings.lookbackDays - 1;
    if (start < 0) throw new Error('Insufficient H5 volatility warmup');
    const history = days.slice(start, index);
    const returns = history.slice(1).map(({ markets }, i) =>
      H5_MARKETS.reduce((sum, symbol) => sum + (markets[symbol][3] / history[i].markets[symbol][3] - 1) / 2, 0));
    const mean = returns.reduce((sum, value) => sum + value, 0) / returns.length;
    const squares = returns.reduce((sum, value) => sum + (value - mean) ** 2, 0);
    const volatility = Math.sqrt(365 * squares / (returns.length - 1));
    schedule.push(equalH5Weights(openTime, volatility ? Math.min(1, settings.targetAnnualVol / volatility) : 1));
  }
  return schedule;
}

/** Timing control with the same target exposures, assigned to different rebalance dates. */
export function randomizeH5(schedule: readonly H1Rebalance[], seed: number): H1Rebalance[] {
  const random = seededRandom(seed);
  const allocations = schedule.map(({ weights }) => weights);
  for (let last = allocations.length - 1; last > 0; last--) {
    const pick = Math.floor(random() * (last + 1));
    [allocations[pick], allocations[last]] = [allocations[last], allocations[pick]];
  }
  return schedule.map((row, index) => ({ ...row, weights: allocations[index] }));
}

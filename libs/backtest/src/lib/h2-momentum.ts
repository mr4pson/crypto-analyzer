import type { H1Basket, H1Day, H1Rebalance } from './h1-portfolio';
import { seededRandom } from './research-random';

const GROSS_EXPOSURE = 0.60;

interface H2Settings {
  momentumDays: number;
  positions: number;
}

export const H2_SETTINGS: readonly H2Settings[] = [
  { momentumDays: 20, positions: 5 },
  { momentumDays: 10, positions: 5 },
  { momentumDays: 30, positions: 5 },
  { momentumDays: 20, positions: 4 },
  { momentumDays: 20, positions: 6 },
];

export function equalWeightPortfolio(baskets: readonly H1Basket[]): H1Rebalance[] {
  return baskets.map(({ openTime, basket }) => ({
    openTime,
    basket,
    weights: new Map(basket.map((symbol) => [symbol, GROSS_EXPOSURE / basket.length])),
  }));
}

/** Basket order already breaks equal scores by trailing turnover, then by symbol. */
export function h2Schedule(
  days: readonly H1Day[], baskets: readonly H1Basket[], { momentumDays, positions }: H2Settings,
): H1Rebalance[] {
  const indexByDay = new Map(days.map(({ openTime }, index) => [openTime, index]));
  return baskets.map(({ openTime, basket }) => {
    const index = indexByDay.get(openTime) ?? -1;
    if (index <= momentumDays) throw new Error('Insufficient H2 signal warmup');
    const history = days.slice(index - momentumDays - 1, index);
    const scored = basket.flatMap((symbol, rank) => {
      if (history.some(({ markets }) => !markets[symbol])) return [];
      const start = history[0].markets[symbol][3];
      const end = history[momentumDays].markets[symbol][3];
      return [{ symbol, rank, momentum: end / start - 1 }];
    });
    scored.sort((a, b) => b.momentum - a.momentum || a.rank - b.rank);
    return { openTime, basket: scored.map(({ symbol }) => symbol),
      weights: new Map(scored.slice(0, positions).map(({ symbol }) => [symbol, GROSS_EXPOSURE / positions])) };
  });
}

/** Retain the random name assigned to each uninterrupted reference position when eligible. */
export function randomizeH2(schedule: readonly H1Rebalance[], seed: number): H1Rebalance[] {
  const random = seededRandom(seed);
  const assignments = new Map<string, string>();
  return schedule.map(({ openTime, basket, weights }) => {
    const available = new Set(basket);
    for (const [reference, symbol] of assignments) {
      if (!weights.has(reference) || !available.delete(symbol)) assignments.delete(reference);
    }
    const candidates = [...available];
    const targets = new Map<string, number>();
    for (const [reference, weight] of weights) {
      let symbol = assignments.get(reference);
      if (!symbol) {
        [symbol] = candidates.splice(Math.floor(random() * candidates.length), 1);
        assignments.set(reference, symbol);
      }
      targets.set(symbol, weight);
    }
    return { openTime, basket, weights: targets };
  });
}

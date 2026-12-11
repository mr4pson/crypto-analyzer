import { describe, expect, it } from 'vitest';
import { UTC_DAY_MS, type H1Bar, type H1Day, type H1Rebalance } from './h1-portfolio';
import { equalWeightPortfolio, h2Schedule, randomizeH2 } from './h2-momentum';

const monday = Date.parse('2023-09-25');
const symbols = ['A-USDT', 'B-USDT', 'C-USDT', 'D-USDT'];
const basket = { openTime: monday, basket: symbols, quoteTurnover: [4, 3, 2, 1], eligibleMarkets: 4 };

function day(daysBefore: number, closes: number[]): H1Day {
  const openTime = monday - daysBefore * UTC_DAY_MS;
  const markets = Object.fromEntries(closes.map((close, index) => {
    const bar: H1Bar = [openTime, close, openTime, close, 10];
    return [symbols[index], bar];
  }));
  return { openTime, markets };
}

describe('H2 schedules', () => {
  it('ranks relative returns using only prior closes, keeps tied turnover order and admits negative leaders', () => {
    const days = [day(3, [100, 100, 100, 100]), day(2, [95, 95, 96]),
      day(1, [80, 90, 90, 110]), day(0, [10_000, 1, 1, 1])];
    const settings = { momentumDays: 2, positions: 2 };
    const [target] = h2Schedule(days, [basket], settings);
    expect([...target.weights]).toEqual([['B-USDT', 0.30], ['C-USDT', 0.30]]);
    expect(target.basket).toEqual(['B-USDT', 'C-USDT', 'A-USDT']);
    expect(h2Schedule([...days.slice(0, -1), day(0, [1, 1, 1, 10_000])], [basket], settings))
      .toEqual([target]);
    expect([...h2Schedule(days, [basket], { ...settings, positions: 4 })[0].weights.values()])
      .toEqual([0.15, 0.15, 0.15]);
  });

  it('allocates the same gross exposure to all members of the unfiltered basket', () => {
    expect([...equalWeightPortfolio([basket])[0].weights]).toEqual(symbols.map((s) => [s, 0.15]));
  });

  it('preserves random assignments for continuing slots and replaces names that leave the basket', () => {
    const initial = { ...basket, weights: new Map([[symbols[0], 0.3], [symbols[1], 0.3]]) };
    const [first] = randomizeH2([initial], 1);
    const occupied = [...first.weights.keys()];
    const schedule: H1Rebalance[] = [initial,
      { ...initial, openTime: monday + UTC_DAY_MS, basket: symbols.filter((s) => s !== occupied[0]) }];
    const result = randomizeH2(schedule, 1);
    expect(result).toEqual(randomizeH2(schedule, 1));
    expect(result[1].weights.size).toBe(2);
    expect(result[1].weights.has(occupied[0])).toBe(false);
    expect(result[1].weights.has(occupied[1])).toBe(true);
  });
});

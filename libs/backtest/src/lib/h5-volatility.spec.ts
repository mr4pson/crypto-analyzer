import { describe, expect, it } from 'vitest';
import { UTC_DAY_MS, type H1Day } from './h1-portfolio';
import { equalH5Weights, h5Schedule, randomizeH5 } from './h5-volatility';

const from = Date.parse('2017-02-01');
const settings = { lookbackDays: 2, targetAnnualVol: 0.35 };

function tape(btc: number[], eth = btc): H1Day[] {
  return btc.map((price, i) => {
    const t = from + (i - 3) * UTC_DAY_MS;
    return { openTime: t, markets: {
      'BTC-USD': [t, price, t, price, 0],
      'ETH-USD': [t, eth[i], t, eth[i], 0],
    } };
  });
}

describe('H5 monthly exposure', () => {
  it('uses only prior closes and annualized sample volatility', () => {
    const result = h5Schedule(tape([100, 110, 99, 999, 555]), from, settings);
    expect(result).toEqual(h5Schedule(tape([100, 110, 99, 1]), from, settings));
    expect(result).toHaveLength(1);
    for (const weight of result[0].weights.values()) {
      expect(weight).toBeCloseTo(0.35 / Math.sqrt(365 * 0.02) / 2, 12);
    }
  });

  it('averages returns before computing volatility and caps exposure at one', () => {
    for (const rows of [tape([100, 110, 99, 99], [100, 90, 99, 99]), tape([1, 1, 1, 1])]) {
      expect(h5Schedule(rows, from, settings)).toEqual([equalH5Weights(from, 1)]);
    }
  });

  it('requires a full warmup', () => {
    expect(() => h5Schedule(tape([1, 2, 3, 4]).slice(1), from, settings)).toThrow(/warmup/);
  });

  it('shuffles exposure reproducibly while preserving dates and allocations', () => {
    const rows = Array.from({ length: 10 }, (_, i) => equalH5Weights(i, i / 10));
    const shuffled = randomizeH5(rows, 1);
    expect(shuffled).toEqual(randomizeH5(rows, 1));
    expect(shuffled).not.toEqual(rows);
    expect(shuffled.map(r => r.openTime)).toEqual(rows.map(r => r.openTime));
    expect(shuffled.map(r => r.weights.get('BTC-USD')).sort()).toEqual(rows.map(r => r.weights.get('BTC-USD')));
  });
});

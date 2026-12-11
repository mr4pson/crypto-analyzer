import { describe, expect, it } from 'vitest';
import { createSpotFillSimulator, getRiskProfileSpec } from '@crypto-analyzer/core';
import {
  checkH1Tape, h1Schedule, randomizeH1, reconstructH1Basket, runH1Portfolio, UTC_DAY_MS,
  type H1Bar, type H1Day,
} from './h1-portfolio';

const monday = Date.parse('2024-01-01');
const A = 'AAA-USDT';
const B = 'BBB-USDT';

function bar(day: number, open: number, close = open, volume = 1): H1Bar {
  return [day, open, day + UTC_DAY_MS - 60_000, close, volume];
}

describe('H1 point-in-time basket and momentum', () => {
  it('ranks closed quote volume and excludes only notices published by execution day', () => {
    const days = Array.from({ length: 33 }, (_, index) => {
      const openTime = monday + (index - 31) * UTC_DAY_MS;
      return {
        openTime,
        markets: {
          [A]: bar(openTime, 1, 1 + index / 5, index === 31 ? 9_999 : 1),
          [B]: bar(openTime, 1, 1 + index / 10, 2),
          'NEW-USDT': bar(openTime, 1, 1, 10_000),
        },
      };
    });
    delete days[1].markets['NEW-USDT'];
    const lateNotice = { symbol: B, announcedAt: monday + 1, effectiveAt: monday + UTC_DAY_MS };
    const basket = reconstructH1Basket(days, monday, [lateNotice]);
    expect(basket[0].basket).toEqual([B, A]);
    expect(reconstructH1Basket(days, monday, [{ ...lateNotice, announcedAt: monday }])[0].basket).toEqual([A]);
    expect(reconstructH1Basket(days, monday, [{
      symbol: B, announcedAt: monday - 2 * UTC_DAY_MS, effectiveAt: monday - UTC_DAY_MS, resumedAt: monday,
    }])[0].basket).toEqual([B, A]);
    const settings = { momentumDays: 20, volatilityDays: 20 };
    const targets = h1Schedule(days, basket, settings);
    days[31].markets[A] = bar(monday, 0.01, 0.01, 999_999);
    expect(h1Schedule(days, basket, settings)).toEqual(targets);
    expect(targets[0].weights.get(A)).toBeGreaterThan(0);
    expect(randomizeH1(targets, 8)).toEqual(randomizeH1(targets, 8));
    expect([...randomizeH1(targets, 8)[0].weights.values()]).toEqual([...targets[0].weights.values()]);
  });

  it('caps the gross allocation and leaves unsupported windows in cash', () => {
    const days = Array.from({ length: 32 }, (_, index) => {
      const openTime = monday + (index - 31) * UTC_DAY_MS;
      const markets = Object.fromEntries(Array.from({ length: 16 }, (_, symbol) =>
        [`M${String(symbol).padStart(2, '0')}-USDT`, bar(openTime, 100, 100 * 1.01 ** index)]));
      return { openTime, markets };
    });
    const basket = reconstructH1Basket(days, monday, []);
    const [target] = h1Schedule(days, basket, { momentumDays: 20, volatilityDays: 20 });
    expect(target.basket).toHaveLength(15);
    expect(target.basket).not.toContain('M15-USDT');
    expect([...target.weights.values()].reduce((sum, value) => sum + value, 0)).toBeCloseTo(0.60, 12);
    const missing = [...days.slice(0, 15), { ...days[15], markets: {} }, ...days.slice(16)];
    expect(h1Schedule(missing, basket, { momentumDays: 20, volatilityDays: 20 })[0].weights.size).toBe(0);
  });

  it('rejects missing days and out-of-session bars', () => {
    expect(() => checkH1Tape([{ openTime: monday, markets: {} },
      { openTime: monday + 2 * UTC_DAY_MS, markets: {} }], [])).toThrow(/consecutive/);
    expect(() => checkH1Tape([{ openTime: monday, markets: { [A]: bar(monday + UTC_DAY_MS, 100) } }], []))
      .toThrow(/Invalid H1 bar/);
  });
});

describe('H1 portfolio ledger', () => {
  const following = monday + UTC_DAY_MS;
  const start = { openTime: monday, basket: [A], weights: new Map([[A, 0.15]]) };
  const initial = { openTime: monday, markets: { [A]: bar(monday, 100) } };
  const followingBar = { openTime: following, markets: { [A]: bar(following, 110, 111) } };

  it('shares cash across sleeves, marks at the close and charges round-trip costs', () => {
    const fillDay = { openTime: monday, markets: { [A]: bar(monday, 100, 102), [B]: bar(monday, 100, 102) } };
    const target = { ...start, basket: [A, B], weights: new Map([[A, 0.5], [B, 0.5]]) };
    const ledger = runH1Portfolio([fillDay], [target], [], 1);
    const stressed = runH1Portfolio([fillDay], [target], [], 2);
    expect(ledger.fills).toBe(2);
    expect(ledger.cash).toBeCloseTo(0, 9);
    expect(ledger.equity[0].equity).toBeCloseTo(102_000 / (100.05 * 1.001), 8);
    expect(ledger.closedPnl).toEqual([]);
    expect(stressed.equity[0].equity).toBeLessThan(ledger.equity[0].equity);
  });

  it('sells on an executable open after a notice, or books no proceeds when unavailable', () => {
    const notice = { symbol: A, announcedAt: monday + 60_000, effectiveAt: following + 60_000 };
    const ledger = runH1Portfolio([initial, followingBar], [start], [notice], 1);
    expect(ledger.delistings).toEqual([{ symbol: A, time: following, reason: 'sale' }]);
    expect(ledger.closedPnl[0]).toBeCloseTo(1.5 * (109.945 * 0.999 - 100.05 * 1.001), 10);
    const missing: H1Day = { openTime: following, markets: {} };
    expect(() => runH1Portfolio([initial, missing], [start], [], 1)).toThrow(/Unverified trading gap/);
    const lost = runH1Portfolio([initial, missing], [start], [notice], 1);
    expect(lost.delistings).toEqual([{ symbol: A, time: notice.effectiveAt, reason: 'write-off' }]);
    expect(lost.closedPnl[0]).toBeCloseTo(-150.225075, 10);
    expect(lost.fills).toBe(1);
  });

  it('skips unavailable entry prices', () => {
    const ledger = runH1Portfolio([{ openTime: monday, markets: {} }], [start], [], 1);
    expect(ledger.cash).toBe(1_000);
    expect(ledger.fills).toBe(0);
  });

  it('matches spot-v1 cash for an equal-size fill on the same two opens', () => {
    const simulate = createSpotFillSimulator(getRiskProfileSpec('conservative'), { positionFraction: 0.15 });
    const candle = { openTime: monday, open: 100, high: 101, low: 99, close: 100, volume: 1 };
    const [buy] = simulate({ action: 'open_long', candle, position: undefined,
      exposure: { positions: 0, cost: 0, availableCash: 1_000 } }).fills;
    const [sell] = simulate({ action: 'close_long', candle: {
      ...candle, openTime: following, open: 110, high: 112, low: 109, close: 111,
    }, position: buy, exposure: null }).fills;
    const sameSize = { ...start, weights: new Map([[A, buy.quantity / 10]]) };
    const exit = { ...start, openTime: following, weights: new Map<string, number>() };
    const ledger = runH1Portfolio([initial, followingBar], [sameSize, exit], [], 1);
    expect(ledger.cash).toBeCloseTo(1_000 + (sell.realized_pnl ?? NaN), 8);
    expect(ledger.fees).toBeCloseTo(buy.fee + sell.fee, 8);
  });
});

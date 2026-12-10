import { ema } from './ema';
import { sma } from './sma';

describe('sma', () => {
  it('computes a simple moving average', () => {
    const r = sma([1, 2, 3, 4, 5], 3);
    expect(r[0]).toBeNaN();
    expect(r[1]).toBeNaN();
    expect(r.slice(2)).toEqual([2, 3, 4]);
  });

  it('rejects invalid periods', () => {
    expect(() => sma([1], 0)).toThrow(RangeError);
  });
});

describe('ema', () => {
  it('seeds with SMA and applies smoothing', () => {
    const r = ema([1, 2, 3, 4, 5], 3);
    expect(r[1]).toBeNaN();
    expect(r[2]).toBeCloseTo(2);
    expect(r[3]).toBeCloseTo(3); // 4*0.5 + 2*0.5
    expect(r[4]).toBeCloseTo(4);
  });

  it('returns all NaN when data is shorter than period', () => {
    expect(ema([1, 2], 3).every(Number.isNaN)).toBe(true);
  });
});

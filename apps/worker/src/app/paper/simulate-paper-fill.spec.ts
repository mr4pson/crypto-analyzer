import { simulatePaperFill } from './simulate-paper-fill';

describe('simulatePaperFill', () => {
  it('opens and closes the same quantity with adverse slippage and both fees', () => {
    const buy = simulatePaperFill('open_long', 100, undefined);
    if (!buy) throw new Error('Expected a buy');
    expect(buy.side).toBe('buy');
    expect(buy.price).toBeCloseTo(100.05);
    const cost = Number(buy.price) * Number(buy.quantity) + Number(buy.fee);
    expect(cost).toBeLessThanOrEqual(100);
    expect(cost).toBeCloseTo(100, 9);

    const sell = simulatePaperFill('close_long', 110, buy);
    if (!sell) throw new Error('Expected a sell');
    expect(sell.side).toBe('sell');
    expect(sell.price).toBeCloseTo(109.945);
    expect(sell.quantity).toBe(buy.quantity);
    expect(sell.realized_pnl).toBeCloseTo(9.670494, 6);
  });

  it('keeps one long position and ignores invalid prices and short signals', () => {
    const buy = simulatePaperFill('open_long', 100, undefined);
    if (!buy) throw new Error('Expected a buy');
    expect(simulatePaperFill('open_long', 101, buy)).toBeNull();
    expect(simulatePaperFill('close_long', 101, undefined)).toBeNull();
    expect(simulatePaperFill('open_short', 101, undefined)).toBeNull();
    expect(simulatePaperFill('open_long', 0, undefined)).toBeNull();
  });
});

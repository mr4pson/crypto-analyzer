import { timeframeToMs } from './timeframe';

describe('timeframeToMs', () => {
  it('converts timeframes to milliseconds', () => {
    expect(timeframeToMs('1m')).toBe(60_000);
    expect(timeframeToMs('1h')).toBe(3_600_000);
    expect(timeframeToMs('1d')).toBe(86_400_000);
  });
});

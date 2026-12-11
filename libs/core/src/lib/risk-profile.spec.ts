import { getRiskProfileSpec, RISK_PROFILES } from './risk-profile';

describe('risk profiles', () => {
  it('defines two spot profiles with different risk and no margin', () => {
    const conservative = getRiskProfileSpec('conservative');
    const aggressive = getRiskProfileSpec('aggressive');

    expect(RISK_PROFILES).toEqual(['conservative', 'aggressive']);
    expect(conservative.allowShorts).toBe(false);
    expect(conservative.maxLeverage).toBe(1);
    expect(aggressive.allowShorts).toBe(false);
    expect(aggressive.maxLeverage).toBe(1);
    expect(aggressive.maxExposureFraction).toBeLessThanOrEqual(1);
    expect(aggressive.riskFraction).toBeGreaterThan(conservative.riskFraction);
    expect(aggressive.maxDrawdownPct).toBeGreaterThan(conservative.maxDrawdownPct);
  });

  it('applies the configured drawdown override to conservative only', () => {
    expect(getRiskProfileSpec('conservative', 4).maxDrawdownPct).toBe(4);
    expect(getRiskProfileSpec('aggressive', 4).maxDrawdownPct).toBe(15);
  });
});

export const RISK_PROFILES = ['conservative', 'aggressive'] as const;
export type RiskProfileId = (typeof RISK_PROFILES)[number];

/**
 * Risk parameters supported by the spot paper simulator.
 */
export interface RiskProfileSpec {
  readonly id: RiskProfileId;
  readonly label: string;
  readonly description: string;
  readonly allowShorts: boolean;
  /** Maximum leverage; 1 means spot / no leverage. */
  readonly maxLeverage: number;
  /** Risk per trade as a fraction of reference capital (e.g. 0.005 = 0.5%). */
  readonly riskFraction: number;
  /** Default stop-loss distance from entry price as a fraction (e.g. 0.02 = 2%). */
  readonly stopDistance: number;
  /** Maximum total open cost across markets in a quote currency, as a fraction of capital. */
  readonly maxExposureFraction: number;
  readonly maxPositions: number;
  /** Daily realized-loss halt threshold as a fraction of capital (e.g. 0.02 = 2%). */
  readonly dailyLossFraction: number;
  /** Maximum portfolio drawdown in percent before new entries are blocked. */
  readonly maxDrawdownPct: number;
}

export const RISK_PROFILE_SPECS: Readonly<Record<RiskProfileId, RiskProfileSpec>> = {
  conservative: {
    id: 'conservative',
    label: 'Conservative',
    description: 'Long-only spot with smaller positions and tighter loss limits.',
    allowShorts: false,
    maxLeverage: 1,
    riskFraction: 0.005,
    stopDistance: 0.02,
    maxExposureFraction: 0.6,
    maxPositions: 3,
    dailyLossFraction: 0.02,
    maxDrawdownPct: 5,
  },
  aggressive: {
    id: 'aggressive',
    label: 'Aggressive',
    description: 'Long-only spot with larger positions and wider loss limits.',
    allowShorts: false,
    maxLeverage: 1,
    riskFraction: 0.015,
    stopDistance: 0.025,
    maxExposureFraction: 0.9,
    maxPositions: 5,
    dailyLossFraction: 0.05,
    maxDrawdownPct: 15,
  },
};

export function getRiskProfileSpec(profile: RiskProfileId, conservativeDrawdownPct?: number): RiskProfileSpec {
  const spec = RISK_PROFILE_SPECS[profile];
  return profile === 'conservative' && conservativeDrawdownPct !== undefined
    ? { ...spec, maxDrawdownPct: conservativeDrawdownPct }
    : spec;
}

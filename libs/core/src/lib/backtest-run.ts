import type { Timeframe } from './timeframe';

export type BacktestRunStatus = 'queued' | 'running' | 'completed' | 'failed';

export interface SidewaysFilterSettings {
  lookbackBars: number;
  /** Absolute close-to-close change as a fraction (0.03 = 3%). */
  maxDrift: number;
  maxEfficiency: number;
}

export const DEFAULT_SIDEWAYS_FILTER: Readonly<SidewaysFilterSettings> = {
  lookbackBars: 168, maxDrift: 0.03, maxEfficiency: 0.08,
};

export interface BacktestRunSummary {
  runId: string;
  createdAt: number;
  status: BacktestRunStatus;
  exchange: string;
  symbol: string;
  timeframe: Timeframe;
  returnPct: number | null;
  tradeCount: number | null;
}

export interface BacktestRunPage {
  runs: BacktestRunSummary[];
  nextBefore: string | null;
}

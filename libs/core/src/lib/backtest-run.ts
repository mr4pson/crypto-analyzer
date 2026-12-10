import type { Timeframe } from './timeframe';

export type BacktestRunStatus = 'queued' | 'running' | 'completed' | 'failed';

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

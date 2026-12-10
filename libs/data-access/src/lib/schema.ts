import type { ColumnType, Generated } from 'kysely';
import type { BacktestRunStatus, SignalAction, Timeframe } from '@crypto-analyzer/core';

export interface SymbolsTable {
  id: Generated<number>;
  exchange: string;
  symbol: string;
}

/** DECIMAL columns are returned by mysql2 as strings. */
export interface CandlesTable {
  symbol_id: number;
  timeframe: Timeframe;
  open_time: number;
  open: number | string;
  high: number | string;
  low: number | string;
  close: number | string;
  volume: number | string;
}

export interface BacktestRunsTable {
  id: string;
  symbol_id: number;
  created_at: number;
  status: Generated<BacktestRunStatus>;
  request: ColumnType<string | null, string | null, never>;
  result: string | null;
  error: string | null;
}

export interface CandleClosedOutboxTable {
  id: Generated<number>;
  symbol_id: number;
  timeframe: Timeframe;
  open_time: number;
  payload: string;
  delivered_at: number | null;
}

export interface PaperSignalEvaluationsTable {
  event_id: string;
  symbol_id: number;
  timeframe: Timeframe;
  open_time: number;
  evaluated_at: number;
  action: SignalAction | null;
  reason: string | null;
}

export interface Database {
  symbols: SymbolsTable;
  candles: CandlesTable;
  backtest_runs: BacktestRunsTable;
  candle_closed_outbox: CandleClosedOutboxTable;
  paper_signal_evaluations: PaperSignalEvaluationsTable;
}

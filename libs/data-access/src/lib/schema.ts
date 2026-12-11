import type { ColumnType, Generated } from 'kysely';
import type { BacktestRunStatus, RiskProfileId, Side, SignalAction, Timeframe } from '@crypto-analyzer/core';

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
  paper_processed: Generated<0 | 1>;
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

export interface PaperFillsTable {
  candle_event_id: number;
  signal_event_id: string | null;
  symbol_id: number;
  timeframe: Timeframe;
  filled_at: number;
  side: Side;
  market_open: number | string;
  price: number | string;
  quantity: number | string;
  fee: number | string;
  realized_pnl: number | string | null;
  stop_price: number | string | null;
  execution_reason: Generated<'signal' | 'stop_loss'>;
}

export type PaperRejectionReason =
  | 'invalid_market_price'
  | 'unsupported_market'
  | 'unsupported_action'
  | 'position_already_open'
  | 'no_open_position'
  | 'position_stopped'
  | 'manual_pause'
  | 'daily_loss_limit'
  | 'drawdown_limit'
  | 'position_limit'
  | 'exposure_limit'
  | 'insufficient_cash'
  | 'position_too_small';

export interface PaperRejectionsTable {
  candle_event_id: number;
  signal_event_id: string;
  symbol_id: number;
  timeframe: Timeframe;
  open_time: number;
  action: SignalAction;
  reason: PaperRejectionReason;
}

export interface PaperDailyLossHaltsTable {
  quote: string;
  day_start: number;
  candle_event_id: number;
  realized_pnl: number | string;
}

export interface PaperPortfoliosTable {
  quote: string;
  initial_capital: number | string;
  realized_pnl: number | string;
  open_cost: number | string;
  market_value: number | string;
  open_positions: number;
  equity: number | string;
  peak_equity: number | string;
  updated_at: number;
}

export interface PaperEntryControlTable {
  id: number;
  paused: 0 | 1;
  changed_at: number | null;
}

export interface PaperEntryControlHistoryTable {
  id: Generated<number>;
  paused: 0 | 1;
  changed_at: number;
  reason: string | null;
}

export interface PaperPortfolioHistoryTable {
  id: Generated<number>;
  quote: string;
  candle_event_id: number;
  observed_at: number;
  equity: number | string;
  peak_equity: number | string;
}

export interface TradingRiskProfileTable {
  id: number;
  profile: RiskProfileId;
  changed_at: number | null;
}

export interface TradingRiskProfileHistoryTable {
  id: Generated<number>;
  profile: RiskProfileId;
  changed_at: number;
  reason: string | null;
}

export interface Database {
  symbols: SymbolsTable;
  candles: CandlesTable;
  backtest_runs: BacktestRunsTable;
  candle_closed_outbox: CandleClosedOutboxTable;
  paper_signal_evaluations: PaperSignalEvaluationsTable;
  paper_fills: PaperFillsTable;
  paper_rejections: PaperRejectionsTable;
  paper_risk_books: { quote: string };
  paper_daily_loss_halts: PaperDailyLossHaltsTable;
  paper_portfolios: PaperPortfoliosTable;
  paper_entry_control: PaperEntryControlTable;
  paper_entry_control_history: PaperEntryControlHistoryTable;
  paper_portfolio_history: PaperPortfolioHistoryTable;
  trading_risk_profile: TradingRiskProfileTable;
  trading_risk_profile_history: TradingRiskProfileHistoryTable;
}

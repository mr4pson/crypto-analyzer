import type {
  Candle,
  Position,
  Signal,
  Timeframe,
} from '@crypto-analyzer/core';

/**
 * Everything a strategy may know at decision time.
 * Implementations MUST only expose closed candles up to 
ow (no look-ahead).
 */
export interface MarketContext {
  symbol: string;
  /** openTime of the most recent closed candle. NOT wall-clock time. */
  now: number;
  /** Last count closed candles of the timeframe, oldest first. */
  candles(tf: Timeframe, count: number): Candle[];
  position: Position | null;
  equity: number;
}

/**
 * Pure decision logic. Must not do I/O and must not know whether it runs in
 * a backtest, paper trading or live mode.
 */
export interface Strategy {
  readonly id: string;
  readonly params: Readonly<Record<string, unknown>>;
  onCandle(ctx: MarketContext): Signal | null;
}

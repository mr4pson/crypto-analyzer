import type { Generated } from 'kysely';
import type { Timeframe } from '@crypto-analyzer/core';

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

export interface Database {
  symbols: SymbolsTable;
  candles: CandlesTable;
}

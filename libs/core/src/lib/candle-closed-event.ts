import type { Candle } from './candle';
import type { Timeframe } from './timeframe';

export const CANDLE_CLOSED_STREAM = 'crypto-analyzer:candle.closed';

export interface CandleClosedEvent {
  exchange: string;
  symbol: string;
  timeframe: Timeframe;
  candle: Candle;
}

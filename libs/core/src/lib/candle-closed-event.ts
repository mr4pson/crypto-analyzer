import type { Candle } from './candle';
import type { Timeframe } from './timeframe';

export interface CandleClosedEvent {
  exchange: string;
  symbol: string;
  timeframe: Timeframe;
  candle: Candle;
}

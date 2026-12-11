import type { Candle } from '@crypto-analyzer/core';

export interface ChartTrade {
  entryTime: number;
  exitTime: number;
  pnl: number;
}

export interface ChartCandle {
  /** UTC seconds, as lightweight-charts expects. */
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
}

export interface ChartMarker {
  time: number;
  position: 'aboveBar' | 'belowBar';
  shape: 'arrowUp' | 'arrowDown';
  color: string;
  text: string;
}

export const MARKER_COLORS = { entry: '#2563eb', win: '#16a34a', loss: '#dc2626', flat: '#6b7280' };

export function toChartCandles(candles: readonly Candle[]): ChartCandle[] {
  return candles.map((c) => ({
    time: Math.floor(c.openTime / 1000),
    open: c.open,
    high: c.high,
    low: c.low,
    close: c.close,
  }));
}

/**
 * Entry and exit arrows for each trade, sorted by time. Times are snapped to the bar that
 * contains them; trades outside the shown candles are dropped.
 */
export function toChartMarkers(candles: readonly Candle[], trades: readonly ChartTrade[]): ChartMarker[] {
  if (candles.length === 0) return [];
  const first = candles[0].openTime;
  const step = candles.length > 1 ? candles[1].openTime - candles[0].openTime : 0;
  const last = candles[candles.length - 1].openTime + step;

  const snap = (time: number): number | null => {
    if (time < first || time >= Math.max(last, first + 1)) return null;
    let low = 0;
    let high = candles.length - 1;
    while (low < high) {
      const mid = Math.ceil((low + high) / 2);
      if (candles[mid].openTime <= time) low = mid;
      else high = mid - 1;
    }
    return Math.floor(candles[low].openTime / 1000);
  };

  const markers: ChartMarker[] = [];
  for (const trade of trades) {
    const entry = snap(trade.entryTime);
    if (entry !== null) {
      markers.push({ time: entry, position: 'belowBar', shape: 'arrowUp', color: MARKER_COLORS.entry, text: 'Buy' });
    }
    const exit = snap(trade.exitTime);
    if (exit !== null) {
      const color = trade.pnl > 0 ? MARKER_COLORS.win : trade.pnl < 0 ? MARKER_COLORS.loss : MARKER_COLORS.flat;
      markers.push({
        time: exit,
        position: 'aboveBar',
        shape: 'arrowDown',
        color,
        text: `Sell ${trade.pnl > 0 ? '+' : ''}${trade.pnl.toFixed(2)}`,
      });
    }
  }
  return markers.sort((a, b) => a.time - b.time);
}
import type { Candle } from '@crypto-analyzer/core';
import { MARKER_COLORS, toChartCandles, toChartMarkers } from './backtest-chart-data';

const HOUR = 3_600_000;
const candle = (i: number): Candle => ({ openTime: i * HOUR, open: 10, high: 12, low: 9, close: 11, volume: 1 });
const candles = [0, 1, 2, 3, 4, 5].map(candle);

describe('toChartCandles', () => {
  it('converts open time to UTC seconds', () => {
    expect(toChartCandles([candle(2)])).toEqual([{ time: 7200, open: 10, high: 12, low: 9, close: 11 }]);
  });
});

describe('toChartMarkers', () => {
  it('draws a buy arrow and a colored sell arrow for each trade', () => {
    const markers = toChartMarkers(candles, [
      { entryTime: HOUR, exitTime: 2 * HOUR, pnl: 5.5 },
      { entryTime: 3 * HOUR, exitTime: 4 * HOUR, pnl: -2 },
    ]);
    expect(markers.map((m) => [m.time, m.shape, m.color, m.text])).toEqual([
      [3600, 'arrowUp', MARKER_COLORS.entry, 'Buy'],
      [7200, 'arrowDown', MARKER_COLORS.win, 'Sell +5.50'],
      [10800, 'arrowUp', MARKER_COLORS.entry, 'Buy'],
      [14400, 'arrowDown', MARKER_COLORS.loss, 'Sell -2.00'],
    ]);
  });

  it('snaps a time inside a bar to that bar', () => {
    const [marker] = toChartMarkers(candles, [{ entryTime: 2 * HOUR + 1_000, exitTime: 99 * HOUR, pnl: 0 }]);
    expect(marker.time).toBe(7200);
  });

  it('drops trades outside the shown candles and sorts by time', () => {
    const markers = toChartMarkers(candles, [
      { entryTime: 100 * HOUR, exitTime: 101 * HOUR, pnl: 1 },
      { entryTime: 4 * HOUR, exitTime: 5 * HOUR, pnl: 0 },
      { entryTime: HOUR, exitTime: 2 * HOUR, pnl: 1 },
    ]);
    expect(markers.map((m) => m.time)).toEqual([3600, 7200, 14400, 18000]);
    expect(markers.at(-1)?.color).toBe(MARKER_COLORS.flat);
  });

  it('returns nothing without candles', () => {
    expect(toChartMarkers([], [{ entryTime: 0, exitTime: 1, pnl: 1 }])).toEqual([]);
  });
});
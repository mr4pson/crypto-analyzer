import { TestBed } from '@angular/core/testing';
import type { Candle } from '@crypto-analyzer/core';
import { BacktestChart } from './backtest-chart';

const mocks = vi.hoisted(() => {
  const series = { setData: vi.fn() };
  const timeScale = { fitContent: vi.fn() };
  const chart = { addSeries: vi.fn(() => series), timeScale: vi.fn(() => timeScale), remove: vi.fn(),
    applyOptions: vi.fn() };
  return { series, chart, createChart: vi.fn(() => chart), createSeriesMarkers: vi.fn() };
});

vi.mock('lightweight-charts', () => ({
  CandlestickSeries: 'candlestick',
  createChart: mocks.createChart,
  createSeriesMarkers: mocks.createSeriesMarkers,
}));

const HOUR = 3_600_000;
const candle = (i: number): Candle => ({ openTime: i * HOUR, open: 1, high: 2, low: 0.5, close: 1.5, volume: 1 });

it('draws candles with trade markers and removes the chart on destroy', async () => {
  const fixture = TestBed.createComponent(BacktestChart);
  fixture.componentRef.setInput('candles', [candle(0), candle(1), candle(2)]);
  fixture.componentRef.setInput('trades', [{ entryTime: HOUR, exitTime: 2 * HOUR, pnl: 3 }]);
  await fixture.whenStable();

  expect(mocks.createChart).toHaveBeenCalledTimes(1);
  expect(mocks.series.setData).toHaveBeenCalledWith([
    { time: 0, open: 1, high: 2, low: 0.5, close: 1.5 },
    { time: 3600, open: 1, high: 2, low: 0.5, close: 1.5 },
    { time: 7200, open: 1, high: 2, low: 0.5, close: 1.5 },
  ]);
  const markers = (mocks.createSeriesMarkers.mock.calls[0] as unknown as [unknown, { time: number; text: string }[]])[1];
  expect(markers.map((m) => [m.time, m.text])).toEqual([[3600, 'Buy'], [7200, 'Sell +3.00']]);

  const root = document.documentElement;
  root.classList.toggle('app-dark');
  await Promise.resolve();
  expect(mocks.chart.applyOptions).toHaveBeenCalledWith(expect.objectContaining({
    layout: expect.objectContaining({ textColor: expect.any(String) }),
  }));
  expect(mocks.createChart).toHaveBeenCalledTimes(1);
  fixture.destroy();
  root.classList.toggle('app-dark');
  expect(mocks.chart.remove).toHaveBeenCalledTimes(1);
});

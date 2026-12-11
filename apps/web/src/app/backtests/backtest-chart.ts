import { ChangeDetectionStrategy, Component, ElementRef, afterRenderEffect, input, viewChild } from '@angular/core';
import type { Candle } from '@crypto-analyzer/core';
import {
  CandlestickSeries,
  createChart,
  createSeriesMarkers,
  type IChartApi,
  type SeriesMarker,
  type Time,
  type UTCTimestamp,
} from 'lightweight-charts';
import { toChartCandles, toChartMarkers, type ChartTrade } from './backtest-chart-data';

/** Candlestick chart with buy/sell arrows for the trades of a backtest. */
@Component({
  selector: 'app-backtest-chart',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<div #host class="chart" role="img" [attr.aria-label]="label()"></div>`,
  styleUrl: './backtest-chart.scss',
})
export class BacktestChart {
  readonly candles = input.required<readonly Candle[]>();
  readonly trades = input<readonly ChartTrade[]>([]);
  readonly label = input('Price chart with trade markers');
  private readonly host = viewChild.required<ElementRef<HTMLDivElement>>('host');

  constructor() {
    afterRenderEffect((onCleanup) => {
      const candles = this.candles();
      const trades = this.trades();
      const element = this.host().nativeElement;
      const style = getComputedStyle(element);
      const text = style.getPropertyValue('--p-text-color').trim() || '#64748b';
      const grid = style.getPropertyValue('--p-content-border-color').trim() || '#e2e8f0';

      const chart: IChartApi = createChart(element, {
        autoSize: true,
        height: 360,
        layout: { background: { color: 'transparent' }, textColor: text },
        grid: { vertLines: { color: grid }, horzLines: { color: grid } },
        rightPriceScale: { borderColor: grid },
        timeScale: { borderColor: grid, timeVisible: true, secondsVisible: false },
      });
      const series = chart.addSeries(CandlestickSeries, {
        upColor: '#16a34a',
        downColor: '#dc2626',
        wickUpColor: '#16a34a',
        wickDownColor: '#dc2626',
        borderVisible: false,
      });
      series.setData(toChartCandles(candles).map((c) => ({ ...c, time: c.time as UTCTimestamp })));
      createSeriesMarkers(
        series,
        toChartMarkers(candles, trades).map(
          (m): SeriesMarker<Time> => ({ ...m, time: m.time as UTCTimestamp }),
        ),
      );
      chart.timeScale().fitContent();
      onCleanup(() => chart.remove());
    });
  }
}
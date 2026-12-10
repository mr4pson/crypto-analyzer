import { DatePipe, DecimalPipe } from '@angular/common';
import { afterRenderEffect, Component, computed, ElementRef, input, viewChild } from '@angular/core';

export interface PortfolioPoint {
  eventId: string;
  observedAt: number;
  equity: number;
  drawdownPct: number;
}

@Component({
  selector: 'app-paper-history-chart',
  imports: [DatePipe, DecimalPipe],
  template: `
    <figure>
      <figcaption>
        <strong>{{ title() }}</strong>
        @if (points()[selectedIndex()]; as selected) {
          <span>{{ selected[metric()] | number:'1.2-4' }}{{ unit() }}</span>
        }
      </figcaption>
      <div class="plot">
        <div class="axis" aria-hidden="true">
          <span>{{ bounds().max | number:'1.0-2' }}{{ unit() }}</span>
          <span>{{ bounds().mid | number:'1.0-2' }}{{ unit() }}</span>
          <span>{{ bounds().min | number:'1.0-2' }}{{ unit() }}</span>
        </div>
        <canvas #chart role="img" [attr.aria-label]="title() + ' over time'">{{ title() }} over time</canvas>
        <div class="dates" aria-hidden="true">
          <span>{{ timeRange().start | date:'MM-dd HH:mm':'UTC' }}</span>
          <span>{{ timeRange().end | date:'MM-dd HH:mm':'UTC' }} UTC</span>
        </div>
      </div>
    </figure>
  `,
  styles: `
    :host { display: block; min-width: 0; }
    figure { margin: 0; }
    figcaption {
      display: flex; justify-content: space-between; align-items: baseline;
      flex-wrap: wrap; gap: 0.35rem; margin-bottom: 0.75rem;
    }
    figcaption span { font-weight: 600; font-variant-numeric: tabular-nums; }
    .plot { display: grid; grid-template-columns: auto minmax(0, 1fr); column-gap: 0.5rem; }
    canvas {
      display: block; width: 100%; height: 10.25rem;
      background: linear-gradient(var(--p-content-border-color), var(--p-content-border-color)) top / 100% 1px,
        linear-gradient(var(--p-content-border-color), var(--p-content-border-color)) center / 100% 1px,
        linear-gradient(var(--p-content-border-color), var(--p-content-border-color)) bottom / 100% 1px;
      background-repeat: no-repeat;
    }
    .axis, .dates {
      display: flex; justify-content: space-between; font-size: 0.75rem;
      color: var(--p-text-muted-color); font-variant-numeric: tabular-nums;
    }
    .axis { flex-direction: column; text-align: right; }
    .dates { grid-column: 2; flex-wrap: wrap; gap: 0.25rem; margin-top: 0.375rem; }
  `,
})
export class PaperHistoryChart {
  readonly points = input.required<readonly PortfolioPoint[]>();
  readonly metric = input.required<'equity' | 'drawdownPct'>();
  readonly selectedIndex = input.required<number>();
  private readonly canvas = viewChild.required<ElementRef<HTMLCanvasElement>>('chart');
  protected readonly title = computed(() => (this.metric() === 'equity' ? 'Equity' : 'Drawdown'));
  protected readonly unit = computed(() => (this.metric() === 'drawdownPct' ? '%' : ''));
  protected readonly timeRange = computed(() => {
    const points = this.points();
    return points.length ? { start: points[0].observedAt, end: points[points.length - 1].observedAt }
      : { start: null, end: null };
  });
  protected readonly bounds = computed(() => {
    const metric = this.metric();
    const values = this.points().map((point) => point[metric]);
    if (!values.length) return { min: 0, mid: 0.5, max: 1 };
    const low = Math.min(...values);
    const high = Math.max(...values);
    const pad = Math.max((high - low) * 0.08, Math.abs(high) * 0.001, 0.01);
    const min = metric === 'equity' ? low - pad : 0;
    const max = metric === 'equity' ? high + pad : Math.max(0.1, high + pad);
    return { min, mid: (min + max) / 2, max };
  });

  constructor() {
    afterRenderEffect((onCleanup) => {
      const canvas = this.canvas().nativeElement;
      const points = this.points();
      const metric = this.metric();
      const bounds = this.bounds();
      const selected = this.selectedIndex();
      const render = () => this.draw(canvas, points, metric, bounds, selected);
      render();
      if (typeof ResizeObserver !== 'undefined') {
        const observer = new ResizeObserver(render);
        observer.observe(canvas);
        onCleanup(() => observer.disconnect());
      }
    });
  }

  private draw(
    canvas: HTMLCanvasElement,
    points: readonly PortfolioPoint[],
    metric: 'equity' | 'drawdownPct',
    bounds: { min: number; max: number },
    selected: number,
  ): void {
    const { width, height } = canvas.getBoundingClientRect();
    if (!width || !height || !points.length) return;
    const context = canvas.getContext('2d');
    if (!context) return;

    const scale = window.devicePixelRatio || 1;
    canvas.width = Math.round(width * scale);
    canvas.height = Math.round(height * scale);
    context.setTransform(scale, 0, 0, scale, 0, 0);
    const margin = 5;
    const firstTime = points[0].observedAt;
    const range = points[points.length - 1].observedAt - firstTime;
    const x = (point: PortfolioPoint) => range > 0
      ? margin + (point.observedAt - firstTime) / range * (width - 2 * margin)
      : width / 2;
    const y = (point: PortfolioPoint) => height - margin -
      (point[metric] - bounds.min) / (bounds.max - bounds.min) * (height - 2 * margin);
    const color = metric === 'equity' ? '#11866f' : '#b56b23';
    context.lineWidth = 2;
    context.lineJoin = 'round';
    context.strokeStyle = color;
    context.beginPath();
    context.moveTo(x(points[0]), y(points[0]));
    for (const point of points.slice(1)) context.lineTo(x(point), y(point));
    context.stroke();

    const marker = points[selected];
    if (marker) {
      context.fillStyle = color;
      context.beginPath();
      context.arc(x(marker), y(marker), 4, 0, 2 * Math.PI);
      context.fill();
    }
  }
}

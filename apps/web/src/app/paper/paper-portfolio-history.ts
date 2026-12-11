import { DatePipe } from '@angular/common';
import { HttpClient } from '@angular/common/http';
import { Component, computed, inject, input, signal } from '@angular/core';
import { toObservable, toSignal } from '@angular/core/rxjs-interop';
import { catchError, map, of, startWith, switchMap } from 'rxjs';
import { PaperHistoryChart, type PortfolioPoint } from './paper-history-chart';

type HistoryView =
  | { status: 'loading' | 'error' }
  | { status: 'ready'; points: PortfolioPoint[] };

export type HistoryPeriod = 'latest' | '24h' | '7d' | '30d' | 'custom';

const HOUR = 3_600_000;
const DAY = 24 * HOUR;
const PRESET_MS: Record<'24h' | '7d' | '30d', number> = {
  '24h': DAY,
  '7d': 7 * DAY,
  '30d': 30 * DAY,
};

/** `YYYY-MM-DD` as UTC midnight in ms, or null if it is not a valid date. */
function utcDay(value: string): number | null {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return null;
  const ms = Date.parse(`${value}T00:00:00Z`);
  return Number.isNaN(ms) ? null : ms;
}

@Component({
  selector: 'app-paper-portfolio-history',
  imports: [DatePipe, PaperHistoryChart],
  templateUrl: './paper-portfolio-history.html',
  styleUrl: './paper-portfolio-history.scss',
})
export class PaperPortfolioHistory {
  readonly portfolios = input<readonly { quote: string }[]>([]);
  private readonly http = inject(HttpClient);
  private readonly quoteChoice = signal<string | null>(null);
  private readonly selectedEvent = signal<string | null>(null);
  protected readonly period = signal<HistoryPeriod>('latest');
  protected readonly customFrom = signal('');
  protected readonly customTo = signal('');
  /** Moment the preset was picked: a preset window is [anchor - length, now). */
  private readonly anchor = signal(Date.now());

  /** UTC range in ms (`from` inclusive, `to` exclusive); `error` when custom dates are inconsistent. */
  protected readonly range = computed<{
    from?: number;
    to?: number;
    error?: string;
  }>(() => {
    const period = this.period();
    if (period === 'latest') return {};
    if (period !== 'custom') return { from: this.anchor() - PRESET_MS[period] };
    const from = utcDay(this.customFrom());
    const endDay = utcDay(this.customTo());
    const to = endDay === null ? undefined : endDay + DAY; // the end date itself is included
    if (from !== null && to !== undefined && from >= to)
      return { error: 'The start date must not be after the end date.' };
    return { from: from ?? undefined, to };
  });

  private readonly query = computed(() => {
    const { from, to } = this.range();
    const params = new URLSearchParams();
    if (from !== undefined) params.set('from', String(from));
    if (to !== undefined) params.set('to', String(to));
    return params;
  });
  private readonly request = computed(() => {
    const portfolios = this.portfolios();
    const current = this.quoteChoice();
    const quote =
      portfolios.find((portfolio) => portfolio.quote === current)?.quote ??
      portfolios[0]?.quote;
    if (!quote || this.range().error) return null;
    const params = new URLSearchParams(this.query());
    if (params.size) params.set('limit', '1000');
    const search = params.toString();
    return {
      quote,
      url: `/api/paper/portfolios/${encodeURIComponent(quote)}/history${search ? `?${search}` : ''}`,
    };
  });
  protected readonly quote = computed(() => {
    const portfolios = this.portfolios();
    const current = this.quoteChoice();
    return (
      portfolios.find((portfolio) => portfolio.quote === current)?.quote ??
      portfolios[0]?.quote
    );
  });
  protected readonly exportUrl = computed(() => {
    const quote = this.quote();
    if (!quote || this.range().error) return null;
    const params = new URLSearchParams({ format: 'csv' });
    for (const [key, value] of this.query()) params.set(key, value);
    return `/api/paper/portfolios/${encodeURIComponent(quote)}/history/export?${params}`;
  });
  protected readonly history = toSignal(
    toObservable(this.request).pipe(
      switchMap((request) =>
        request
          ? this.http.get<{ points: PortfolioPoint[] }>(request.url).pipe(
              map(({ points }): HistoryView => ({ status: 'ready', points })),
              catchError(() => of<HistoryView>({ status: 'error' })),
              startWith<HistoryView>({ status: 'loading' }),
            )
          : of<HistoryView>({ status: 'ready', points: [] }),
      ),
    ),
    { initialValue: { status: 'loading' } as HistoryView },
  );
  protected readonly selectedIndex = computed(() => {
    const view = this.history();
    if (view.status !== 'ready') return 0;
    const index = view.points.findIndex(
      (point) => point.eventId === this.selectedEvent(),
    );
    return index >= 0 ? index : view.points.length - 1;
  });

  protected selectQuote(event: Event): void {
    this.selectedEvent.set(null);
    this.quoteChoice.set((event.target as HTMLSelectElement).value);
  }

  protected selectPeriod(event: Event): void {
    this.selectedEvent.set(null);
    this.anchor.set(Date.now());
    this.period.set((event.target as HTMLSelectElement).value as HistoryPeriod);
  }

  protected setCustom(bound: 'from' | 'to', event: Event): void {
    this.selectedEvent.set(null);
    (bound === 'from' ? this.customFrom : this.customTo).set(
      (event.target as HTMLInputElement).value,
    );
  }

  protected inspect(event: Event): void {
    const view = this.history();
    if (view.status === 'ready') {
      const index = (event.target as HTMLInputElement).valueAsNumber;
      this.selectedEvent.set(view.points[index]?.eventId ?? null);
    }
  }
}

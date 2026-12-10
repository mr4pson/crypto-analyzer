import { DatePipe } from '@angular/common';
import { HttpClient } from '@angular/common/http';
import { Component, computed, inject, input, signal } from '@angular/core';
import { toObservable, toSignal } from '@angular/core/rxjs-interop';
import { catchError, map, of, startWith, switchMap } from 'rxjs';
import { PaperHistoryChart, type PortfolioPoint } from './paper-history-chart';

type HistoryView = { status: 'loading' | 'error' } | { status: 'ready'; points: PortfolioPoint[] };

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
  private readonly request = computed(() => {
    const portfolios = this.portfolios();
    const current = this.quoteChoice();
    const quote = portfolios.find((portfolio) => portfolio.quote === current)?.quote ?? portfolios[0]?.quote;
    return quote ? { quote } : null;
  });
  protected readonly quote = computed(() => this.request()?.quote);
  protected readonly history = toSignal(toObservable(this.request).pipe(
    switchMap((request) => request
      ? this.http.get<{ points: PortfolioPoint[] }>(`/api/paper/portfolios/${encodeURIComponent(request.quote)}/history`).pipe(
        map(({ points }): HistoryView => ({ status: 'ready', points })),
        catchError(() => of<HistoryView>({ status: 'error' })),
        startWith<HistoryView>({ status: 'loading' }),
      )
      : of<HistoryView>({ status: 'ready', points: [] })),
  ), { initialValue: { status: 'loading' } as HistoryView });
  protected readonly selectedIndex = computed(() => {
    const view = this.history();
    if (view.status !== 'ready') return 0;
    const index = view.points.findIndex((point) => point.eventId === this.selectedEvent());
    return index >= 0 ? index : view.points.length - 1;
  });

  protected selectQuote(event: Event): void {
    this.selectedEvent.set(null);
    this.quoteChoice.set((event.target as HTMLSelectElement).value);
  }

  protected inspect(event: Event): void {
    const view = this.history();
    if (view.status === 'ready') {
      const index = (event.target as HTMLInputElement).valueAsNumber;
      this.selectedEvent.set(view.points[index]?.eventId ?? null);
    }
  }
}

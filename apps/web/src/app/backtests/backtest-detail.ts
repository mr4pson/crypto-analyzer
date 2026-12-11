import { TradeNumberPipe } from '../trade-number.pipe';
import { LucideArrowLeft, LucideRefreshCw } from '@lucide/angular';
import { DatePipe, DecimalPipe, SlicePipe, UpperCasePipe } from '@angular/common';
import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { Component, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { DEFAULT_SIDEWAYS_FILTER, type BacktestRunStatus, type Candle, type FeeModel, type RiskProfileSpec, type SidewaysFilterSettings, type Timeframe } from '@crypto-analyzer/core';
import { EMPTY, Subject, catchError, combineLatest, startWith, switchMap } from 'rxjs';
import { BacktestChart } from './backtest-chart';
import { backtestStatus } from './backtest-status';

interface BacktestDetailResponse {
  runId: string;
  createdAt: number;
  status: BacktestRunStatus;
  error?: string;
  parameters: {
    exchange: string;
    symbol: string;
    timeframe: Timeframe;
    aggregateFrom?: '1m';
    from: number;
    to: number;
    strategy: { id: 'mean-reversion'; sidewaysFilter?: boolean | SidewaysFilterSettings }
      | { id?: 'ema-cross'; fast: number; slow: number; marketRegimeFilter?: boolean; atrStop?: boolean };
    warmupCandles?: number;
    initialCash: number;
    fees: FeeModel;
    execution?: { version: string; profile: RiskProfileSpec };
  };
  returnPct?: number;
  maxDrawdownPct?: number;
  buyAndHoldReturnPct?: number;
  metrics?: {
    tradeCount: number;
    winRatePct: number | null;
    profitFactor: number | null;
    expectancy: number | null;
    sharpePerBar: number | null;
  };
  trades?: {
    entryTime: number;
    exitTime: number;
    entryPrice: number;
    exitPrice: number;
    quantity: number;
    pnl: number;
  }[];
}

@Component({
  selector: 'app-backtest-detail',
  imports: [TradeNumberPipe, DatePipe, DecimalPipe, SlicePipe, UpperCasePipe, RouterLink, BacktestChart, LucideArrowLeft, LucideRefreshCw],
  templateUrl: './backtest-detail.html',
  styleUrl: './backtests.scss',
})
export class BacktestDetail {
  protected readonly defaultSidewaysFilter = DEFAULT_SIDEWAYS_FILTER;
  private readonly http = inject(HttpClient);
  private readonly route = inject(ActivatedRoute);
  private readonly destroyRef = inject(DestroyRef);
  private pollTimer: ReturnType<typeof setTimeout> | undefined;
  private silentRefresh = false;
  private candlesRunId: string | null = null;
  protected readonly refresh = new Subject<void>();
  protected readonly status = backtestStatus;
  protected readonly run = signal<BacktestDetailResponse | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly loading = signal(true);
  protected readonly shownTrades = signal(25);
  /** 
ull until the chart candles of a completed run are loaded. */
  protected readonly candles = signal<Candle[] | null>(null);
  protected readonly candlesError = signal(false);

  constructor() {
    combineLatest([this.route.paramMap, this.refresh.pipe(startWith(undefined))])
      .pipe(
        switchMap(([parameters]) => {
          if (this.silentRefresh) {
            this.silentRefresh = false; // background poll: keep the page as it is
          } else {
            this.loading.set(true);
            this.run.set(null);
            this.error.set(null);
            this.shownTrades.set(25);
            this.candles.set(null);
            this.candlesError.set(false);
            this.candlesRunId = null;
          }
          const id = encodeURIComponent(parameters.get('runId') ?? '');
          return this.http.get<BacktestDetailResponse>(`/api/backtests/${id}`).pipe(
            catchError((error: HttpErrorResponse) => {
              this.error.set(
                error.status === 404 ? 'Backtest run not found.' : 'Could not load this backtest.',
              );
              this.loading.set(false);
              return EMPTY;
            }),
          );
        }),
        takeUntilDestroyed(),
      )
      .subscribe((run) => {
        this.run.set(run);
        this.loading.set(false);
        this.afterRun(run);
      });
    this.destroyRef.onDestroy(() => clearTimeout(this.pollTimer));
  }

  protected showMoreTrades(): void {
    this.shownTrades.update((count) => count + 25);
  }

  /** Polls while the worker has not finished and loads the chart candles once the run is complete. */
  private afterRun(run: BacktestDetailResponse): void {
    clearTimeout(this.pollTimer);
    if (run.status === 'queued' || run.status === 'running') {
      this.pollTimer = setTimeout(() => {
        this.silentRefresh = true;
        this.refresh.next();
      }, 2000);
    } else if (run.status === 'completed' && this.candlesRunId !== run.runId) {
      this.candlesRunId = run.runId;
      this.loadCandles(run);
    }
  }

  private loadCandles({ parameters }: BacktestDetailResponse): void {
    const params: Record<string, string> = {
      exchange: parameters.exchange,
      symbol: parameters.symbol,
      timeframe: parameters.timeframe,
      from: String(parameters.from),
      to: String(parameters.to),
    };
    if (parameters.aggregateFrom) params['aggregateFrom'] = parameters.aggregateFrom;
    this.http
      .get<{ candles: Candle[] }>('/api/candles', { params })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: ({ candles }) => this.candles.set(candles),
        error: () => this.candlesError.set(true),
      });
  }
}

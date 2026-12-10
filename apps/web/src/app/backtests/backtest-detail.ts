import { DatePipe, DecimalPipe, SlicePipe, UpperCasePipe } from '@angular/common';
import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { Component, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActivatedRoute, RouterLink } from '@angular/router';
import type { BacktestRunStatus, FeeModel, Timeframe } from '@crypto-analyzer/core';
import { Button } from 'primeng/button';
import { Tag } from 'primeng/tag';
import { EMPTY, Subject, catchError, combineLatest, startWith, switchMap } from 'rxjs';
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
    strategy: { fast: number; slow: number };
    initialCash: number;
    fees: FeeModel;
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
  imports: [DatePipe, DecimalPipe, SlicePipe, UpperCasePipe, RouterLink, Button, Tag],
  templateUrl: './backtest-detail.html',
  styleUrl: './backtests.scss',
})
export class BacktestDetail {
  private readonly http = inject(HttpClient);
  private readonly route = inject(ActivatedRoute);
  protected readonly refresh = new Subject<void>();
  protected readonly status = backtestStatus;
  protected readonly run = signal<BacktestDetailResponse | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly loading = signal(true);
  protected readonly shownTrades = signal(25);

  constructor() {
    combineLatest([this.route.paramMap, this.refresh.pipe(startWith(undefined))])
      .pipe(
        switchMap(([parameters]) => {
          this.loading.set(true);
          this.run.set(null);
          this.error.set(null);
          this.shownTrades.set(25);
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
      });
  }

  protected showMoreTrades(): void {
    this.shownTrades.update((count) => count + 25);
  }
}

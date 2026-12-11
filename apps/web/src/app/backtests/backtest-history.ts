import { DatePipe, DecimalPipe, UpperCasePipe } from '@angular/common';
import { HttpClient } from '@angular/common/http';
import { Component, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { RouterLink } from '@angular/router';
import type { BacktestRunPage, BacktestRunSummary } from '@crypto-analyzer/core';
import { Button } from 'primeng/button';
import { Tag } from 'primeng/tag';
import { finalize } from 'rxjs';
import { BacktestForm } from './backtest-form';
import { backtestStatus } from './backtest-status';

@Component({
  selector: 'app-backtest-history',
  imports: [DatePipe, DecimalPipe, UpperCasePipe, RouterLink, Button, Tag, BacktestForm],
  templateUrl: './backtest-history.html',
  styleUrl: './backtests.scss',
})
export class BacktestHistory {
  private readonly http = inject(HttpClient);
  private readonly destroyRef = inject(DestroyRef);
  protected readonly status = backtestStatus;
  protected readonly runs = signal<BacktestRunSummary[]>([]);
  protected readonly nextBefore = signal<string | null>(null);
  protected readonly loading = signal(false);
  protected readonly error = signal(false);

  constructor() {
    this.load();
  }

  protected load(before?: string): void {
    if (this.loading()) return;
    this.loading.set(true);
    this.error.set(false);
    this.http
      .get<BacktestRunPage>('/api/backtests', {
        params: before ? { before } : {},
      })
      .pipe(
        takeUntilDestroyed(this.destroyRef),
        finalize(() => this.loading.set(false)),
      )
      .subscribe({
        next: ({ runs, nextBefore }) => {
          this.runs.update((previous) => (before ? [...previous, ...runs] : runs));
          this.nextBefore.set(nextBefore);
        },
        error: () => this.error.set(true),
      });
  }
}

import { LucidePlay, LucideDownload } from '@lucide/angular';
import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { Component, DestroyRef, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router } from '@angular/router';
import {
  DEFAULT_FORM,
  TIMEFRAME_OPTIONS,
  sourceTimeframe,
  toBackfillBody,
  toBacktestBody,
  validateForm,
  type BacktestFormValue,
} from './backtest-request';

interface BackfillJob {
  id: number;
  status: 'running' | 'done' | 'failed';
  inserted: number;
  error?: string;
}

/** Starts a backtest and downloads the candles it needs from the browser. */
@Component({
  selector: 'app-backtest-form',
  imports: [FormsModule, LucidePlay, LucideDownload],
  templateUrl: './backtest-form.html',
  styleUrl: './backtest-form.scss',
})
export class BacktestForm {
  private readonly http = inject(HttpClient);
  private readonly router = inject(Router);
  private readonly destroyRef = inject(DestroyRef);
  private pollTimer: ReturnType<typeof setTimeout> | undefined;

  protected readonly timeframes = TIMEFRAME_OPTIONS;
  protected readonly periods = [7, 30, 90, 180, 365];
  protected readonly symbol = signal(DEFAULT_FORM.symbol);
  protected readonly strategy = signal(DEFAULT_FORM.strategy);
  protected readonly timeframe = signal(DEFAULT_FORM.timeframe);
  protected readonly days = signal(DEFAULT_FORM.days);
  protected readonly aggregate = signal(DEFAULT_FORM.aggregate);
  protected readonly fast = signal(DEFAULT_FORM.fast);
  protected readonly slow = signal(DEFAULT_FORM.slow);
  protected readonly takerFeePct = signal(DEFAULT_FORM.takerFeePct);
  protected readonly slippagePct = signal(DEFAULT_FORM.slippagePct);
  protected readonly initialCash = signal(DEFAULT_FORM.initialCash);
  protected readonly riskProfile = signal(DEFAULT_FORM.riskProfile);
  protected readonly marketRegimeFilter = signal(DEFAULT_FORM.marketRegimeFilter);
  protected readonly sidewaysFilter = signal(DEFAULT_FORM.sidewaysFilter);
  protected readonly atrStop = signal(DEFAULT_FORM.atrStop);
  protected readonly warmupCandles = signal(DEFAULT_FORM.warmupCandles);

  protected readonly submitting = signal(false);
  protected readonly serverError = signal<string | null>(null);
  protected readonly download = signal<string | null>(null);
  protected readonly downloading = signal(false);

  private readonly value = computed<BacktestFormValue>(() => ({
    strategy: this.strategy(),
    symbol: this.symbol(),
    timeframe: this.timeframe(),
    days: this.days(),
    aggregate: this.aggregate(),
    fast: this.fast(),
    slow: this.slow(),
    takerFeePct: this.takerFeePct(),
    slippagePct: this.slippagePct(),
    initialCash: this.initialCash(),
    riskProfile: this.riskProfile(),
    marketRegimeFilter: this.marketRegimeFilter(),
    sidewaysFilter: this.sidewaysFilter(),
    atrStop: this.atrStop(),
    warmupCandles: this.warmupCandles(),
  }));
  protected readonly errors = computed(() => validateForm(this.value()));
  protected readonly source = computed(() => sourceTimeframe(this.value()));

  constructor() {
    this.destroyRef.onDestroy(() => clearTimeout(this.pollTimer));
  }

  protected start(): void {
    if (this.errors().length || this.submitting()) return;
    this.submitting.set(true);
    this.serverError.set(null);
    this.http.post<{ runId: string }>('/api/backtest', toBacktestBody(this.value())).subscribe({
      next: ({ runId }) => {
        this.submitting.set(false);
        void this.router.navigate(['/backtests', runId]);
      },
      error: (error: HttpErrorResponse) => {
        this.submitting.set(false);
        this.serverError.set(
          error.status === 404
            ? `No candles for ${this.symbol()} yet. Use "Download candles" first.`
            : describe(error, 'Could not start the backtest.'),
        );
      },
    });
  }

  protected downloadCandles(): void {
    if (this.downloading()) return;
    this.downloading.set(true);
    this.download.set('Starting the download…');
    this.http.post<BackfillJob>('/api/backfill', toBackfillBody(this.value())).subscribe({
      next: (job) => this.track(job.id),
      error: (error: HttpErrorResponse) => {
        this.downloading.set(false);
        this.download.set(describe(error, 'Could not start the download.'));
      },
    });
  }

  /** Polls the worker until the download job is finished. */
  private track(id: number): void {
    this.http.get<BackfillJob[]>('/api/backfill').subscribe({
      next: (jobs) => {
        const job = jobs.find((candidate) => candidate.id === id);
        if (!job || job.status === 'running') {
          this.download.set(`Downloading ${this.source()} candles… ${job?.inserted ?? 0} saved`);
          this.pollTimer = setTimeout(() => this.track(id), 2000);
        } else {
          this.downloading.set(false);
          this.download.set(
            job.status === 'done'
              ? `Download finished: ${job.inserted} candles saved.`
              : `Download failed: ${job.error ?? 'unknown error'}`,
          );
        }
      },
      error: () => {
        this.downloading.set(false);
        this.download.set('Lost contact with the worker while downloading.');
      },
    });
  }
}

function describe(error: HttpErrorResponse, fallback: string): string {
  const message = error.error?.message;
  if (typeof message === 'string') return message;
  if (Array.isArray(message)) {
    return message.map((issue: { message?: string }) => issue.message ?? String(issue)).join('; ');
  }
  return fallback;
}

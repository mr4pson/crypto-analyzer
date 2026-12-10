import { Inject, Injectable, Logger } from '@nestjs/common';
import {
  timeframeToMs,
  type Candle,
  type Timeframe,
} from '@crypto-analyzer/core';
import {
  CandleRepository,
  SymbolRepository,
} from '@crypto-analyzer/data-access';

/** The slice of CcxtMarketData that backfill needs. */
export interface HistoryPagesSource {
  historyPages(
    symbol: string,
    tf: Timeframe,
    from: number,
    to: number,
  ): AsyncIterable<Candle[]>;
}

export const HISTORY_SOURCE = Symbol('HISTORY_SOURCE');
export const EXCHANGE_ID = Symbol('EXCHANGE_ID');

export interface BackfillRequest {
  symbol: string;
  timeframe: Timeframe;
  /** openTime (UTC ms) to start from. Ignored where data already exists (resume). */
  from: number;
  /** Exclusive end, UTC ms. Defaults to now. */
  to?: number;
}

export interface BackfillJob {
  id: number;
  request: BackfillRequest & { exchange: string };
  status: 'running' | 'done' | 'failed';
  inserted: number;
  resumedFrom: number;
  startedAt: string;
  finishedAt?: string;
  error?: string;
}

@Injectable()
export class BackfillService {
  private readonly logger = new Logger(BackfillService.name);
  private readonly jobs = new Map<number, BackfillJob>();
  private readonly active = new Set<string>();
  private nextId = 1;

  constructor(
    @Inject(HISTORY_SOURCE) private readonly source: HistoryPagesSource,
    @Inject(EXCHANGE_ID) private readonly exchange: string,
    private readonly symbols: SymbolRepository,
    private readonly candles: CandleRepository,
  ) {}

  list(): BackfillJob[] {
    return [...this.jobs.values()].reverse();
  }

  /** Starts a job in the background; the same (symbol, timeframe) cannot run twice at once. */
  start(request: BackfillRequest): BackfillJob {
    const key = `${request.symbol}|${request.timeframe}`;
    if (this.active.has(key))
      throw new Error(`Backfill for ${key} is already running`);
    this.active.add(key);

    const job: BackfillJob = {
      id: this.nextId++,
      request: { ...request, exchange: this.exchange },
      status: 'running',
      inserted: 0,
      resumedFrom: request.from,
      startedAt: new Date().toISOString(),
    };
    this.jobs.set(job.id, job);

    void this.run(job)
      .catch((err: unknown) => {
        job.status = 'failed';
        job.error = err instanceof Error ? err.message : String(err);
        this.logger.error(`Backfill #${job.id} failed: ${job.error}`);
      })
      .finally(() => {
        job.finishedAt = new Date().toISOString();
        this.active.delete(key);
      });
    return job;
  }

  /** Runs to completion. Exposed for tests and scripts. */
  async run(job: BackfillJob): Promise<void> {
    const { symbol, timeframe, from } = job.request;
    const to = job.request.to ?? Date.now();
    const tfMs = timeframeToMs(timeframe);

    const symbolId = await this.symbols.ensure(this.exchange, symbol);
    const latest = await this.candles.latestOpenTime(symbolId, timeframe);
    const start = latest === null ? from : Math.max(from, latest + tfMs);
    job.resumedFrom = start;
    this.logger.log(
      `Backfill #${job.id} ${this.exchange} ${symbol} ${timeframe} from ${new Date(start).toISOString()}`,
    );

    for await (const page of this.source.historyPages(
      symbol,
      timeframe,
      start,
      to,
    )) {
      job.inserted += await this.candles.upsertMany(symbolId, timeframe, page);
    }
    job.status = 'done';
    this.logger.log(`Backfill #${job.id} done: ${job.inserted} candles`);
  }
}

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
import { CcxtMarketData } from '@crypto-analyzer/exchange';

/** The slice of CcxtMarketData that backfill needs. */
export interface HistoryPagesSource {
  historyPages(
    symbol: string,
    tf: Timeframe,
    from: number,
    to: number,
  ): AsyncIterable<Candle[]>;
}

export const EXCHANGE_ID = Symbol('EXCHANGE_ID');

export interface BackfillRequest {
  symbol: string;
  timeframe: Timeframe;
  /** Start of the requested range, UTC ms. Stored candles are skipped. */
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
    @Inject(CcxtMarketData) private readonly source: HistoryPagesSource,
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
    const now = Date.now();
    const tfMs = timeframeToMs(timeframe);
    // openTime must be before the requested end and at least one candle old.
    const to = Math.min(job.request.to ?? now, now - tfMs + 1);

    const symbolId = await this.symbols.ensure(this.exchange, symbol);
    const missing = await this.candles.missingRanges(
      symbolId,
      timeframe,
      from,
      to,
    );
    job.resumedFrom = missing[0]?.from ?? Math.max(from, to);
    this.logger.log(
      `Backfill #${job.id} ${this.exchange} ${symbol} ${timeframe}: ${missing.length} missing ranges`,
    );

    for (const range of missing) {
      for await (const page of this.source.historyPages(
        symbol,
        timeframe,
        range.from,
        range.to,
      )) {
        job.inserted += await this.candles.upsertMany(symbolId, timeframe, page);
      }
    }
    job.status = 'done';
    this.logger.log(`Backfill #${job.id} done: ${job.inserted} candles`);
  }
}

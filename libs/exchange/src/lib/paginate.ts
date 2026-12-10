import type { Candle } from '@crypto-analyzer/core';

/** Fetches up to `limit` candles whose openTime >= since (like exchange OHLCV endpoints). */
export type FetchPage = (since: number, limit: number) => Promise<Candle[]>;

export interface PaginateOptions {
  /** Page size requested from the exchange. */
  limit?: number;
  /** Wall-clock "now"; candles that have not closed yet are dropped. */
  now?: number;
}

/**
 * Walks [from, to) page by page and yields only CLOSED candles, oldest first,
 * without duplicates. Yielding page by page lets callers persist progress so an
 * interrupted download can resume.
 */
export async function* paginateCandles(
  fetchPage: FetchPage,
  from: number,
  to: number,
  timeframeMs: number,
  options: PaginateOptions = {},
): AsyncGenerator<Candle[]> {
  const limit = options.limit ?? 1000;
  const now = options.now ?? Date.now();
  const end = Math.min(to, now);
  let since = from;

  while (since < end) {
    const page = await fetchPage(since, limit);
    if (page.length === 0) return;

    const closed = page.filter(
      (c) =>
        c.openTime >= since &&
        c.openTime < end &&
        c.openTime + timeframeMs <= now,
    );
    if (closed.length > 0) yield closed;

    const lastOpenTime = page[page.length - 1].openTime;
    const next = lastOpenTime + timeframeMs;
    if (next <= since) return; // exchange made no progress: avoid an endless loop
    since = next;
  }
}

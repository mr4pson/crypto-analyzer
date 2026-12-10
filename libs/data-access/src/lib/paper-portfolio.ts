import { sql } from 'kysely';
import type { Db } from './database';

export function paperQuote(symbol: string): string | undefined {
  return /^[^/:]+\/([A-Z0-9]{1,32})$/i.exec(symbol)?.[1].toUpperCase();
}

export function paperDrawdownPct(equity: number, peakEquity: number): number {
  return (peakEquity - equity) / peakEquity * 100;
}

export function openPaperEntries(db: Db, quote: string) {
  return db.selectFrom('paper_fills as entry')
    .innerJoin('symbols as s', 's.id', 'entry.symbol_id')
    .where('entry.side', '=', 'buy')
    .where((eb) => eb(eb.fn<string>('upper', ['s.symbol']), 'like', `%/${quote}`))
    .where(({ not, exists, selectFrom }) => not(exists(selectFrom('paper_fills as exit')
      .select('exit.candle_event_id').where('exit.side', '=', 'sell')
      .whereRef('exit.symbol_id', '=', 'entry.symbol_id')
      .whereRef('exit.timeframe', '=', 'entry.timeframe')
      .whereRef('exit.filled_at', '>=', 'entry.filled_at'))));
}

/** Runs under the quote currency's transaction lock, after the candle has been marked processed. */
export async function refreshPaperPortfolio(
  db: Db, quote: string, initialCapital: number, reason: 'initialize' | 'mark' | 'exit',
  observation?: { eventId: number; candleClosedAt: number },
): Promise<void> {
  const previous = await db.selectFrom('paper_portfolios')
    .select(['initial_capital', 'realized_pnl', 'peak_equity'])
    .where('quote', '=', quote).executeTakeFirst();
  if (previous && reason === 'initialize') return;

  const realizedPnl = previous && reason !== 'exit'
    ? Number(previous.realized_pnl)
    : await totalRealizedPnl(db, quote);
  const close = sql<string | null>`json_value(mark.payload, '$.candle.close' returning decimal(20,8))`;
  const entries = await openPaperEntries(db, quote)
    .select(({ selectFrom }) => [
      'entry.price', 'entry.quantity', 'entry.fee',
      selectFrom('candle_closed_outbox as mark')
        .select(close.as('close_price'))
        .whereRef('mark.symbol_id', '=', 'entry.symbol_id')
        .whereRef('mark.timeframe', '=', 'entry.timeframe')
        .whereRef('mark.open_time', '>=', 'entry.filled_at')
        .where('mark.paper_processed', '=', 1)
        .where(close, '>', sql<string>`0`)
        .orderBy('mark.open_time', 'desc').limit(1).as('mark_price'),
    ]).execute();

  let marketValue = 0;
  let openCost = 0;
  for (const entry of entries) {
    const quantity = Number(entry.quantity);
    openCost += quantity * Number(entry.price) + Number(entry.fee);
    marketValue += quantity * Number(entry.mark_price ?? entry.price);
  }

  const capital = Number(previous?.initial_capital ?? initialCapital);
  const equity = capital + realizedPnl + marketValue - openCost;
  const snapshot = {
    realized_pnl: realizedPnl,
    open_cost: openCost,
    market_value: marketValue,
    open_positions: entries.length,
    equity,
    peak_equity: Math.max(Number(previous?.peak_equity ?? capital), equity),
    updated_at: Date.now(),
  };
  await db.insertInto('paper_portfolios').values({ quote, initial_capital: capital, ...snapshot })
    .onDuplicateKeyUpdate(snapshot).execute();

  if (observation) {
    const last = await db.selectFrom('paper_portfolio_history').select('observed_at')
      .where('quote', '=', quote).orderBy('id', 'desc').limit(1).executeTakeFirst();
    // Different markets can settle out of timestamp order. An observed valuation never goes backwards.
    const observedAt = Math.max(Number(last?.observed_at ?? 0), observation.candleClosedAt);
    await db.insertInto('paper_portfolio_history').values({
      quote, candle_event_id: observation.eventId, observed_at: observedAt, equity, peak_equity: snapshot.peak_equity,
    }).execute();
  }
}

async function totalRealizedPnl(db: Db, quote: string): Promise<number> {
  const row = await db.selectFrom('paper_fills as f')
    .innerJoin('symbols as s', 's.id', 'f.symbol_id')
    .select((eb) => eb.fn.sum<string>('f.realized_pnl').as('realized_pnl'))
    .where('f.realized_pnl', 'is not', null)
    .where((eb) => eb(eb.fn<string>('upper', ['s.symbol']), 'like', `%/${quote}`))
    .executeTakeFirstOrThrow();
  return Number(row.realized_pnl ?? 0);
}

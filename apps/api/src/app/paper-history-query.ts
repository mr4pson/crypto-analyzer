import { BadRequestException } from '@nestjs/common';
import { z } from 'zod';

/** UTC milliseconds, `from` inclusive and `to` exclusive. */
const utcMs = z.coerce.number().int().min(0).max(8_640_000_000_000_000);

function parse<T extends z.ZodType>(schema: T, query: unknown): z.infer<T> {
  const parsed = schema.safeParse(query);
  if (!parsed.success) throw new BadRequestException(parsed.error.issues);
  return parsed.data;
}

const rangeShape = { from: utcMs.optional(), to: utcMs.optional() };
const orderedRange = (range: { from?: number; to?: number }) =>
  range.from === undefined || range.to === undefined || range.from < range.to;
const rangeIssue = {
  message: '`from` must be earlier than `to`',
  path: ['from'],
};

const historySchema = z
  .strictObject({
    limit: z.coerce.number().int().min(1).max(1000).default(240),
    ...rangeShape,
  })
  .refine(orderedRange, rangeIssue);

const exportSchema = z
  .strictObject({
    format: z.enum(['csv', 'json']).default('csv'),
    ...rangeShape,
  })
  .refine(orderedRange, rangeIssue);

export const EXPORT_ROW_LIMIT = 50_000;

export function parsePortfolioHistoryQuery(query: unknown) {
  const { limit, from, to } = parse(historySchema, query);
  return { limit, range: { from, to } };
}

export function parsePortfolioExportQuery(query: unknown) {
  const { format, from, to } = parse(exportSchema, query);
  return { format, range: { from, to } };
}

export interface HistoryRow {
  observedAt: number;
  equity: number;
  peakEquity: number;
  drawdownPct: number;
}

/** CSV with an ISO-8601 UTC timestamp, one line per valuation, oldest first. */
export function portfolioHistoryCsv(rows: readonly HistoryRow[]): string {
  const lines = rows.map((r) =>
    [
      new Date(r.observedAt).toISOString(),
      r.equity,
      r.peakEquity,
      r.drawdownPct,
    ].join(','),
  );
  return ['observed_at_utc,equity,peak_equity,drawdown_pct', ...lines, ''].join(
    '\n',
  );
}

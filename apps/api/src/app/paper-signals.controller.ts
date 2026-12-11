import { APP_ENV, type AppEnv } from '@crypto-analyzer/config';
import { BadRequestException, Controller, Get, Inject, Param, Query, Res } from '@nestjs/common';
import { PaperExecutionRepository, PaperSignalRepository } from '@crypto-analyzer/data-access';
import { z } from 'zod';
import { EXPORT_ROW_LIMIT, parsePortfolioExportQuery, parsePortfolioHistoryQuery, portfolioHistoryCsv } from './paper-history-query';
import { parsePaperLimit } from './paper-list-query';

const quoteCode = z.string().regex(/^[A-Za-z0-9]{1,32}$/).toUpperCase();

@Controller('paper')
export class PaperSignalsController {
  constructor(
    private readonly paperSignals: PaperSignalRepository,
    private readonly execution: PaperExecutionRepository,
    @Inject(APP_ENV) private readonly env: Pick<AppEnv, 'PAPER_MAX_DRAWDOWN_PCT'>,
  ) {}

  @Get('signals')
  async list(@Query() query: unknown) {
    return { signals: await this.paperSignals.listSignals(parsePaperLimit(query)) };
  }

  @Get('fills')
  async fills(@Query() query: unknown) {
    return { fills: await this.execution.listFills(parsePaperLimit(query)) };
  }

  @Get('rejections')
  async rejections(@Query() query: unknown) {
    return { rejections: await this.execution.listRejections(parsePaperLimit(query)) };
  }

  @Get('portfolios')
  async portfolios(@Query() query: unknown) {
    return { portfolios: await this.execution.listPortfolios(parsePaperLimit(query), this.env.PAPER_MAX_DRAWDOWN_PCT) };
  }

  @Get('portfolios/:quote/history')
  async portfolioHistory(@Param('quote') quote: string, @Query() query: unknown) {
    const currency = parseQuote(quote);
    const { limit, range } = parsePortfolioHistoryQuery(query);
    return { points: await this.execution.portfolioHistory(currency, limit, range) };
  }

  /** GET /api/paper/portfolios/USDT/history/export?from=<utc ms>&to=<utc ms>&format=csv|json */
  @Get('portfolios/:quote/history/export')
  async exportPortfolioHistory(
    @Param('quote') quote: string,
    @Query() query: unknown,
    @Res({ passthrough: true }) res: { setHeader(name: string, value: string): unknown },
  ) {
    const currency = parseQuote(quote);
    const { format, range } = parsePortfolioExportQuery(query);
    const points = await this.execution.portfolioHistory(currency, EXPORT_ROW_LIMIT, range);
    res.setHeader('Content-Disposition', `attachment; filename="paper-${currency}-history.${format}"`);
    if (format === 'json') return { points };
    res.setHeader('Content-Type', 'text/csv; charset=utf-8');
    return portfolioHistoryCsv(points);
  }
}

function parseQuote(quote: string): string {
  const parsed = quoteCode.safeParse(quote);
  if (!parsed.success) throw new BadRequestException(parsed.error.issues);
  return parsed.data;
}

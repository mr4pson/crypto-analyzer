import { APP_ENV, type AppEnv } from '@crypto-analyzer/config';
import { BadRequestException, Controller, Get, Inject, Param, Query } from '@nestjs/common';
import { PaperExecutionRepository, PaperSignalRepository } from '@crypto-analyzer/data-access';
import { z } from 'zod';
import { parsePaperLimit } from './paper-list-query';

const portfolioHistoryQuery = z.strictObject({
  limit: z.coerce.number().int().min(1).max(1000).default(240),
});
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
    const currency = quoteCode.safeParse(quote);
    if (!currency.success) throw new BadRequestException(currency.error.issues);
    const parsed = portfolioHistoryQuery.safeParse(query);
    if (!parsed.success) throw new BadRequestException(parsed.error.issues);
    return { points: await this.execution.portfolioHistory(currency.data, parsed.data.limit) };
  }
}

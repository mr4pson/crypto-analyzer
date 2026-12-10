import { APP_ENV, type AppEnv } from '@crypto-analyzer/config';
import { BadRequestException, Controller, Get, Inject, Query } from '@nestjs/common';
import { PaperExecutionRepository, PaperSignalRepository } from '@crypto-analyzer/data-access';
import { z } from 'zod';

const listQuery = z.strictObject({
  limit: z.coerce.number().int().min(1).max(100).default(20),
});

function parseLimit(query: unknown): number {
  const parsed = listQuery.safeParse(query);
  if (!parsed.success) throw new BadRequestException(parsed.error.issues);
  return parsed.data.limit;
}

@Controller('paper')
export class PaperSignalsController {
  constructor(
    private readonly paperSignals: PaperSignalRepository,
    private readonly execution: PaperExecutionRepository,
    @Inject(APP_ENV) private readonly env: Pick<AppEnv, 'PAPER_MAX_DRAWDOWN_PCT'>,
  ) {}

  @Get('signals')
  async list(@Query() query: unknown) {
    return { signals: await this.paperSignals.listSignals(parseLimit(query)) };
  }

  @Get('fills')
  async fills(@Query() query: unknown) {
    return { fills: await this.execution.listFills(parseLimit(query)) };
  }

  @Get('rejections')
  async rejections(@Query() query: unknown) {
    return { rejections: await this.execution.listRejections(parseLimit(query)) };
  }

  @Get('portfolios')
  async portfolios(@Query() query: unknown) {
    return { portfolios: await this.execution.listPortfolios(parseLimit(query), this.env.PAPER_MAX_DRAWDOWN_PCT) };
  }
}

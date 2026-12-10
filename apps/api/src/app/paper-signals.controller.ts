import { APP_ENV, type AppEnv } from '@crypto-analyzer/config';
import { Controller, Get, Inject, Query } from '@nestjs/common';
import { PaperExecutionRepository, PaperSignalRepository } from '@crypto-analyzer/data-access';
import { parsePaperLimit } from './paper-list-query';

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
}

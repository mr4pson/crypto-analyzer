import {
  Inject,
  Injectable,
  Logger,
  type BeforeApplicationShutdown,
  type OnApplicationBootstrap,
} from '@nestjs/common';
import { APP_ENV, type AppEnv } from '@crypto-analyzer/config';
import { PaperExecutionRepository } from '@crypto-analyzer/data-access';
import { PaperSignalService } from './paper-signal.service';
import { PAPER_DAILY_LOSS_LIMIT, simulatePaperFill } from './simulate-paper-fill';

const INTERVAL_MS = 1_000;
const MAX_EVENTS_PER_POLL = 50;

@Injectable()
export class PaperExecutionWorker implements OnApplicationBootstrap, BeforeApplicationShutdown {
  private readonly logger = new Logger(PaperExecutionWorker.name);
  private timer?: ReturnType<typeof setInterval>;
  private processing?: Promise<void>;
  private stopping = false;

  constructor(
    @Inject(APP_ENV) private readonly env: AppEnv,
    private readonly signals: PaperSignalService,
    private readonly execution: PaperExecutionRepository,
  ) {}

  onApplicationBootstrap(): void {
    if (!this.env.PAPER_EXECUTION_ENABLED || this.env.TRADING_MODE !== 'paper') return;
    this.timer = setInterval(() => this.poll(), INTERVAL_MS);
    this.poll();
  }

  async beforeApplicationShutdown(): Promise<void> {
    this.stopping = true;
    clearInterval(this.timer);
    await this.processing;
  }

  private poll(): void {
    if (this.stopping || this.processing) return;
    this.processing = this.processCandles()
      .catch((error: unknown) => this.logger.warn(error))
      .finally(() => {
        this.processing = undefined;
      });
  }

  private async processCandles(): Promise<void> {
    for (let index = 0; index < MAX_EVENTS_PER_POLL && !this.stopping; index++) {
      const next = await this.execution.nextEvent();
      if (!next) return;
      // Store the decision before advancing so the next candle can use it after a restart.
      await this.signals.evaluate(String(next.id), next.event);
      await this.execution.settle(next.id, { simulate: simulatePaperFill, dailyLossLimit: PAPER_DAILY_LOSS_LIMIT });
    }
  }
}

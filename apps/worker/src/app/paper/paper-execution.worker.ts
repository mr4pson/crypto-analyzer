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
import { createPaperFillSimulator, PAPER_REFERENCE_CAPITAL } from './simulate-paper-fill';

const INTERVAL_MS = 1_000;
const MAX_EVENTS_PER_POLL = 50;

@Injectable()
export class PaperExecutionWorker implements OnApplicationBootstrap, BeforeApplicationShutdown {
  private readonly logger = new Logger(PaperExecutionWorker.name);
  private timer?: ReturnType<typeof setInterval>;
  private processing?: Promise<void>;
  private stopping = false;
  private initialized = false;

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
    if (!this.initialized) {
      await this.execution.initializePortfolios(PAPER_REFERENCE_CAPITAL);
      this.initialized = true;
    }
    for (let index = 0; index < MAX_EVENTS_PER_POLL && !this.stopping; index++) {
      const next = await this.execution.nextEvent();
      if (!next) return;
      // Store the decision before advancing so the next candle can use it after a restart.
      await this.signals.evaluate(String(next.id), next.event);
      await this.execution.settle(next.id, {
        createSimulator: createPaperFillSimulator,
        initialCapital: PAPER_REFERENCE_CAPITAL,
        defaultProfile: this.env.TRADING_RISK_PROFILE,
        conservativeDrawdownPct: this.env.PAPER_MAX_DRAWDOWN_PCT,
      });
    }
  }
}

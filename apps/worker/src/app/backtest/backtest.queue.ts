import {
  Inject,
  Injectable,
  Logger,
  type BeforeApplicationShutdown,
  type OnApplicationBootstrap,
} from '@nestjs/common';
import { APP_ENV, type AppEnv } from '@crypto-analyzer/config';
import { BacktestRunRepository } from '@crypto-analyzer/data-access';
import { Queue, Worker } from 'bullmq';
import { BacktestService } from './backtest.service';

const QUEUE_NAME = 'crypto-analyzer-backtests';
const DISPATCH_INTERVAL_MS = 1_000;
type BacktestJob = { runId: string };

@Injectable()
export class BacktestQueue
  implements OnApplicationBootstrap, BeforeApplicationShutdown
{
  private readonly logger = new Logger(BacktestQueue.name);
  private queue?: Queue<BacktestJob>;
  private worker?: Worker<BacktestJob>;
  private timer?: ReturnType<typeof setInterval>;
  private dispatching?: Promise<void>;

  constructor(
    @Inject(APP_ENV) private readonly env: AppEnv,
    private readonly runs: BacktestRunRepository,
    private readonly backtest: BacktestService,
  ) {}

  onApplicationBootstrap(): void {
    const connection = redisConnection(this.env.REDIS_URL);
    const queue = new Queue<BacktestJob>(QUEUE_NAME, {
      connection: {
        ...connection,
        enableOfflineQueue: false,
        maxRetriesPerRequest: 1,
      },
    });
    this.queue = queue;
    this.worker = new Worker<BacktestJob>(
      QUEUE_NAME,
      (job) => this.backtest.process(job.data.runId),
      { connection: { ...connection, maxRetriesPerRequest: null } },
    );
    queue.on('error', (error) => this.logger.error(error.message));
    this.worker.on('error', (error) => this.logger.error(error.message));
    this.timer = setInterval(() => this.dispatch(queue), DISPATCH_INTERVAL_MS);
    this.dispatch(queue);
  }

  async beforeApplicationShutdown(): Promise<void> {
    clearInterval(this.timer);
    await this.worker?.close();
    await this.queue?.close();
    await this.dispatching;
  }

  private dispatch(queue: Queue<BacktestJob>): void {
    if (this.dispatching) return;
    this.dispatching = this.reconcile(queue)
      .catch((error: unknown) => this.logger.warn(error))
      .finally(() => {
        this.dispatching = undefined;
      });
  }

  private async reconcile(queue: Queue<BacktestJob>): Promise<void> {
    // MySQL keeps accepted requests even if this process or Redis goes offline.
    for (const runId of await this.runs.pendingIds()) {
      const job = await queue.getJob(runId);
      if (!job) {
        await queue.add(
          'run',
          { runId },
          {
            jobId: runId,
            attempts: 3,
            backoff: { type: 'exponential', delay: 1_000 },
            removeOnComplete: true,
            removeOnFail: { age: 86_400, count: 1_000 },
          },
        );
      } else if (await job.isFailed()) {
        await this.runs.fail(runId, 'Backtest processing failed after retries');
      }
    }
  }
}

function redisConnection(value: string) {
  const url = new URL(value);
  const db = Number(url.pathname.slice(1));
  if (
    !['redis:', 'rediss:'].includes(url.protocol) ||
    !url.hostname ||
    !Number.isSafeInteger(db) ||
    db < 0
  ) {
    throw new Error('REDIS_URL must specify a Redis host and database number');
  }
  return {
    host: url.hostname.replace(/^\[|\]$/g, ''),
    port: Number(url.port || '6379'),
    username: decodeURIComponent(url.username) || undefined,
    password: decodeURIComponent(url.password) || undefined,
    db,
    ...(url.protocol === 'rediss:' ? { tls: {} } : {}),
  };
}

import type { BacktestRunStatus } from '@crypto-analyzer/core';

export const backtestStatus = {
  queued: { label: 'Queued', severity: 'secondary' },
  running: { label: 'Running', severity: 'info' },
  completed: { label: 'Completed', severity: 'success' },
  failed: { label: 'Failed', severity: 'danger' },
} as const satisfies Record<BacktestRunStatus, { label: string; severity: string }>;

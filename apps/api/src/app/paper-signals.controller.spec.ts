import { BadRequestException } from '@nestjs/common';
import { getRiskProfileSpec } from '@crypto-analyzer/core';
import type {
  PaperExecutionRepository,
  PaperSignalRepository,
  TradingRiskProfileRepository,
} from '@crypto-analyzer/data-access';
import { PaperSignalsController } from './paper-signals.controller';

const point = {
  eventId: '1',
  observedAt: Date.UTC(2026, 11, 10, 12, 30),
  equity: 999.5,
  peakEquity: 1000,
  drawdownPct: 0.05,
};

function setup() {
  const calls: unknown[][] = [];
  const execution = {
    portfolioHistory: async (...args: unknown[]) => {
      calls.push(args);
      return [point];
    },
  } as unknown as PaperExecutionRepository;
  const headers: Record<string, string> = {};
  const res = {
    setHeader: (name: string, value: string) => void (headers[name] = value),
  };
  const riskProfiles = {
    status: async () => ({
      profile: 'conservative',
      spec: getRiskProfileSpec('conservative'),
      changedAt: null,
    }),
  } as unknown as TradingRiskProfileRepository;
  const controller = new PaperSignalsController(
    {} as PaperSignalRepository,
    execution,
    riskProfiles,
    { PAPER_MAX_DRAWDOWN_PCT: 5, TRADING_RISK_PROFILE: 'conservative' },
  );
  return { controller, calls, headers, res };
}

describe('PaperSignalsController history', () => {
  it('passes the UTC range to the repository', async () => {
    const { controller, calls } = setup();
    await controller.portfolioHistory('usdt', {
      from: '1000',
      to: '2000',
      limit: '10',
    });
    expect(calls[0]).toEqual(['USDT', 10, { from: 1000, to: 2000 }]);
  });

  it('keeps the default of the latest 240 valuations', async () => {
    const { controller, calls } = setup();
    await controller.portfolioHistory('USDT', {});
    expect(calls[0]).toEqual(['USDT', 240, { from: undefined, to: undefined }]);
  });

  it('rejects an inverted range and a bad currency', async () => {
    const { controller } = setup();
    await expect(
      controller.portfolioHistory('USDT', { from: '5', to: '1' }),
    ).rejects.toBeInstanceOf(BadRequestException);
    await expect(
      controller.portfolioHistory('US/DT', {}),
    ).rejects.toBeInstanceOf(BadRequestException);
  });
});

describe('PaperSignalsController export', () => {
  it('returns a csv attachment', async () => {
    const { controller, calls, headers, res } = setup();
    const body = await controller.exportPortfolioHistory(
      'usdt',
      { from: '1' },
      res,
    );
    expect(body).toContain('observed_at_utc,equity,peak_equity,drawdown_pct');
    expect(body).toContain('2026-12-10T12:30:00.000Z,999.5,1000,0.05');
    expect(headers['Content-Type']).toBe('text/csv; charset=utf-8');
    expect(headers['Content-Disposition']).toBe(
      'attachment; filename="paper-USDT-history.csv"',
    );
    expect(calls[0]).toEqual(['USDT', 50_000, { from: 1, to: undefined }]);
  });

  it('returns json when requested', async () => {
    const { controller, headers, res } = setup();
    const body = await controller.exportPortfolioHistory(
      'USDT',
      { format: 'json' },
      res,
    );
    expect(body).toEqual({ points: [point] });
    expect(headers['Content-Type']).toBeUndefined();
    expect(headers['Content-Disposition']).toContain('.json');
  });
});

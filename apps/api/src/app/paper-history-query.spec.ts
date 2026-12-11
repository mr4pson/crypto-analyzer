import { BadRequestException } from '@nestjs/common';
import {
  parsePortfolioExportQuery,
  parsePortfolioHistoryQuery,
  portfolioHistoryCsv,
} from './paper-history-query';

describe('parsePortfolioHistoryQuery', () => {
  it('keeps the previous defaults when no filters are given', () => {
    expect(parsePortfolioHistoryQuery({})).toEqual({
      limit: 240,
      range: { from: undefined, to: undefined },
    });
  });

  it('accepts a UTC millisecond range', () => {
    expect(
      parsePortfolioHistoryQuery({ from: '1000', to: '2000', limit: '5' }),
    ).toEqual({
      limit: 5,
      range: { from: 1000, to: 2000 },
    });
  });

  it.each([
    [{ from: '2000', to: '1000' }],
    [{ from: '1000', to: '1000' }],
    [{ from: '-1' }],
    [{ from: 'yesterday' }],
    [{ limit: '1001' }],
    [{ unknown: '1' }],
  ])('rejects %j', (query) => {
    expect(() => parsePortfolioHistoryQuery(query)).toThrow(
      BadRequestException,
    );
  });
});

describe('parsePortfolioExportQuery', () => {
  it('defaults to csv', () => {
    expect(parsePortfolioExportQuery({}).format).toBe('csv');
  });

  it('rejects unknown formats and bad ranges', () => {
    expect(() => parsePortfolioExportQuery({ format: 'xml' })).toThrow(
      BadRequestException,
    );
    expect(() => parsePortfolioExportQuery({ from: '5', to: '1' })).toThrow(
      BadRequestException,
    );
  });
});

describe('portfolioHistoryCsv', () => {
  it('writes a header and ISO UTC timestamps', () => {
    const csv = portfolioHistoryCsv([
      {
        observedAt: Date.UTC(2026, 11, 10, 12, 30),
        equity: 999.5,
        peakEquity: 1000,
        drawdownPct: 0.05,
      },
    ]);
    expect(csv).toBe(
      'observed_at_utc,equity,peak_equity,drawdown_pct\n2026-12-10T12:30:00.000Z,999.5,1000,0.05\n',
    );
  });

  it('is just a header for an empty history', () => {
    expect(portfolioHistoryCsv([])).toBe(
      'observed_at_utc,equity,peak_equity,drawdown_pct\n',
    );
  });
});

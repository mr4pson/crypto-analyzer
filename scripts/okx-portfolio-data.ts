import { readFileSync } from 'node:fs';
import { checkH1Tape, reconstructH1Basket, UTC_DAY_MS } from '@crypto-analyzer/backtest';
import type { H1Basket, H1Day, H1Delisting } from '@crypto-analyzer/backtest';

type ArchivedDay = H1Day & { archives: [string, string][] };
type NoticeGroup = { symbols: string[]; published: string; effective: string; source: string; resumed?: string };

function date(time: number) {
  return new Date(time).toISOString().slice(0, 10);
}

function readNotices(path: string): H1Delisting[] {
  const groups: NoticeGroup[] = JSON.parse(readFileSync(path, 'utf8').replace(/^\uFEFF/, ''));
  return groups.flatMap(({ symbols, published, effective, source, resumed }) => {
    const url = new URL(source);
    if (url.protocol !== 'https:' || url.hostname !== 'www.okx.com') throw new Error('Expected an OKX notice');
    return symbols.map((symbol) => ({
      symbol, announcedAt: Date.parse(published), effectiveAt: Date.parse(effective),
      resumedAt: resumed === undefined ? undefined : Date.parse(resumed),
    }));
  });
}

function checkArchiveProvenance(days: readonly ArchivedDay[]) {
  const manifest = new Map<string, string>();
  for (const { openTime, archives } of days) {
    if (archives?.length !== 2) throw new Error(`Two archive segments required for ${date(openTime)}`);
    for (const [index, [label, sha256]] of archives.entries()) {
      if (label !== date(openTime + index * UTC_DAY_MS) || !/^[a-f0-9]{64}$/.test(sha256)
          || (manifest.has(label) && manifest.get(label) !== sha256)) {
        throw new Error(`Invalid or inconsistent archive digest for ${label}`);
      }
      manifest.set(label, sha256);
    }
  }
  return Object.fromEntries(manifest);
}

function auditCoverage(days: readonly H1Day[], baskets: readonly H1Basket[], notices: readonly H1Delisting[]) {
  const firstSeen = new Map([['BTC-USDT', days[0].openTime]]);
  for (const { openTime, basket } of baskets) {
    for (const symbol of basket) if (!firstSeen.has(symbol)) firstSeen.set(symbol, openTime);
  }
  const bySymbol = new Map(notices.map((notice) => [notice.symbol, notice]));
  const issues: { symbol: string; from: string; through: string; reason: string }[] = [];
  for (const notice of notices) {
    // A removal window can leave trades on its own date; later trades need another listing episode.
    const dayAfterCutoff = (Math.floor(notice.effectiveAt / UTC_DAY_MS) + 1) * UTC_DAY_MS;
    const unexpected = days.filter(({ openTime, markets }) => openTime >= dayAfterCutoff
      && (markets[notice.symbol]?.[0] ?? Infinity) < (notice.resumedAt ?? Infinity));
    if (unexpected.length) {
      issues.push({ symbol: notice.symbol, from: date(unexpected[0].openTime),
        through: date(unexpected[unexpected.length - 1].openTime), reason: 'unverified resumption' });
    }
  }
  for (const [symbol, since] of firstSeen) {
    const notice = bySymbol.get(symbol);
    let gap: number | undefined;
    for (const day of days) {
      if (day.openTime < since) continue;
      const bar = day.markets[symbol];
      if (bar || (notice && notice.announcedAt < day.openTime + UTC_DAY_MS
          && day.openTime < (notice.resumedAt ?? Infinity))) {
        if (gap !== undefined) {
          issues.push({ symbol, from: date(gap), through: date(day.openTime - UTC_DAY_MS), reason: 'unverified gap' });
          gap = undefined;
        }
      } else {
        gap ??= day.openTime;
      }
    }
    if (gap !== undefined) {
      issues.push({ symbol, from: date(gap), through: date(days[days.length - 1].openTime), reason: 'unverified gap' });
    }
  }
  return issues;
}

export function loadOkxPortfolioData(tapePath: string, noticesPath: string, from: number, end: number) {
  const tape: ArchivedDay[] = readFileSync(tapePath, 'utf8').trim().split(/\r?\n/).map((line) => JSON.parse(line));
  const days = tape.filter(({ openTime }) => openTime < end);
  const trading = days.filter(({ openTime }) => openTime >= from);
  if (trading.length !== (end - from) / UTC_DAY_MS || trading[0]?.openTime !== from) {
    throw new Error('Archive tape does not cover the requested dates');
  }
  const notices = readNotices(noticesPath);
  checkH1Tape(days, notices);
  const archives = checkArchiveProvenance(days);
  const baskets = reconstructH1Basket(days, from, notices);
  const issues = auditCoverage(trading, baskets, notices);
  const audit = { from: date(from), end: date(end), days: trading.length, archives,
    baskets: baskets.map(({ openTime, basket, quoteTurnover, eligibleMarkets }) => ({
      monday: date(openTime), eligibleMarkets,
      ranking: basket.map((symbol, index) => ({ symbol, quoteTurnover: quoteTurnover[index] })),
    })), issues };
  return { days, trading, notices, baskets, audit };
}

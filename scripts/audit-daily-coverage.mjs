import { okx } from 'ccxt';

const exchange = new okx({ enableRateLimit: true, timeout: 12_000 });
const assets = ['BTC', 'ETH', 'SOL', 'XRP', 'DOGE', 'ADA', 'LTC', 'LINK', 'AVAX', 'DOT', 'UNI', 'ATOM'];
const start = Date.UTC(2020, 0, 1);
const split = Date.UTC(2024, 0, 1);
const end = Date.UTC(2026, 11, 1);
const day = 86_400_000;
const iso = (time) => new Date(time).toISOString().slice(0, 10);

async function audit(asset) {
  const instrument = `${asset}-USDT`;
  let cursor = end;
  const rows = new Map();
  while (cursor > start) {
    const reply = await exchange.publicGetMarketHistoryCandles({
      instId: instrument, bar: '1Dutc', after: String(cursor), limit: '300',
    });
    if (reply.code !== '0') throw new Error(`${instrument}: OKX returned ${reply.code}`);
    if (!reply.data.length) break;
    const past = reply.data.map((row) => [Number(row[0]), row]).filter(([time]) => time < cursor);
    if (!past.length) throw new Error(`${instrument}: pagination cursor did not move`);
    cursor = Math.min(...past.map(([time]) => time));
    for (const [time, row] of past) {
      if (time >= start && row[8] === '1') rows.set(time, row);
    }
  }
  const dates = [...rows.keys()].sort((a, b) => a - b);
  const developmentDays = dates.filter((time) => time < split).length;
  const testDays = dates.length - developmentDays;
  const invalid = dates.filter((time) => {
    const row = rows.get(time);
    return time % day !== 0 || !(Number(row[4]) > 0) || !row[7]
      || !Number.isFinite(Number(row[7])) || Number(row[7]) < 0;
  }).length;
  return {
    instrument,
    first: dates.length ? iso(dates[0]) : null,
    last: dates.length ? iso(dates.at(-1)) : null,
    developmentDays, testDays,
    gaps: dates.length ? (dates.at(-1) - dates[0]) / day + 1 - dates.length : null,
    testMissing: (end - split) / day - testDays,
    invalid,
  };
}

try {
  const batches = await Promise.all(Array.from({ length: 3 }, async (_, worker) => {
    const results = [];
    for (const asset of assets.filter((_, index) => index % 3 === worker)) results.push(await audit(asset));
    return results;
  }));
  const results = batches.flat().sort((a, b) => a.instrument.localeCompare(b.instrument));
  console.log(JSON.stringify({ from: iso(start), split: iso(split), to: iso(end), results }, null, 2));
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}

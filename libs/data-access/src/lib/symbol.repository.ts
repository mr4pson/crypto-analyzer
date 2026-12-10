import type { Db } from './database';

export class SymbolRepository {
  constructor(private readonly db: Db) {}

  /** Returns the id of (exchange, symbol), creating the row if needed. */
  async ensure(exchange: string, symbol: string): Promise<number> {
    await this.db
      .insertInto('symbols')
      .values({ exchange, symbol })
      .onDuplicateKeyUpdate({ symbol })
      .execute();
    const row = await this.db
      .selectFrom('symbols')
      .select('id')
      .where('exchange', '=', exchange)
      .where('symbol', '=', symbol)
      .executeTakeFirstOrThrow();
    return row.id;
  }
}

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
    const row = await this.idQuery(exchange, symbol).executeTakeFirstOrThrow();
    return row.id;
  }

  /** Looks up a symbol without creating it. */
  async findId(exchange: string, symbol: string): Promise<number | undefined> {
    const row = await this.idQuery(exchange, symbol).executeTakeFirst();
    return row?.id;
  }

  private idQuery(exchange: string, symbol: string) {
    return this.db
      .selectFrom('symbols')
      .select('id')
      .where('exchange', '=', exchange)
      .where('symbol', '=', symbol);
  }
}

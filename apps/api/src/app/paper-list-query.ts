import { BadRequestException } from '@nestjs/common';
import { z } from 'zod';

const listQuery = z.strictObject({
  limit: z.coerce.number().int().min(1).max(100).default(20),
});

export function parsePaperLimit(query: unknown): number {
  const parsed = listQuery.safeParse(query);
  if (!parsed.success) throw new BadRequestException(parsed.error.issues);
  return parsed.data.limit;
}

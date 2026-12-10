import { existsSync } from 'node:fs';
import { parseEnv, type AppEnv } from './env';

/** Injection token for the validated environment. */
export const APP_ENV = Symbol('APP_ENV');

/**
 * Loads `.env` (if present; real environment variables always win, which is
 * what Docker relies on) and returns the validated configuration.
 */
export function loadEnv(file = '.env'): AppEnv {
  if (existsSync(file)) process.loadEnvFile(file);
  return parseEnv(process.env);
}

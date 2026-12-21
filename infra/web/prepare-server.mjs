import assert from 'node:assert/strict';
import { globSync, readFileSync, unlinkSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

export function prepareServer(output) {
  // Next standalone copies local environment files even with nub --no-env-file.
  for (const file of globSync('**/.env*', { cwd: output })) {
    unlinkSync(join(output, file));
  }

  const server = join(output, 'server-functions/default/apps/web');
  const config = join(server, '.next/required-server-files.json');
  const { cacheHandlers } = JSON.parse(readFileSync(config, 'utf8')).config;
  const handler = '../cache-handlers/redis.ts';
  assert.deepEqual(cacheHandlers, { default: handler, remote: handler });

  // OpenNext 4 overrides both Next 16's top-level and legacy experimental
  // Cache Components handlers. Keep its separate incremental cache for ISR.
  const entry = join(server, 'index.mjs');
  const source = readFileSync(entry, 'utf8');
  const overrides = /cacheHandlers:\{default:[\w$]+\}/g;
  assert.equal(
    source.match(overrides)?.length,
    2,
    'OpenNext overrides changed',
  );
  const replacement = `cacheHandlers:${JSON.stringify(cacheHandlers)}`;
  writeFileSync(entry, source.replace(overrides, replacement));
}

if (import.meta.main) {
  if (process.argv[2] === '--verify') await import('./verify-server.mjs');
  else prepareServer('.open-next');
}

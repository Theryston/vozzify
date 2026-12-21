import { existsSync, readFileSync } from 'node:fs';
import { isIPv4 } from 'node:net';

export function validateSettings(value: unknown) {
  if (!value || typeof value !== 'object') throw new Error('Missing settings');
  const { account, sshIp, alerts, mode, certificate, previewDiff } =
    value as Record<string, unknown>;
  if (typeof account !== 'string' || !/^\d{12}$/.test(account)) {
    throw new Error('Invalid deployment account');
  }
  if (typeof sshIp !== 'string' || !isIPv4(sshIp) || sshIp === '0.0.0.0') {
    throw new Error('Expected one operator IPv4 address');
  }
  if (
    typeof alerts !== 'string' ||
    !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(alerts)
  ) {
    throw new Error('Missing alert address');
  }
  if (mode !== 'restore' && mode !== 'preview' && mode !== 'public') {
    throw new Error('Select restore, preview or public explicitly');
  }
  if (
    mode === 'public' &&
    (typeof certificate !== 'string' ||
      !certificate.startsWith(`arn:aws:acm:us-east-1:${account}:certificate/`))
  )
    throw new Error('Validated ACM certificate required for public traffic');
  return {
    account,
    sshIp,
    alerts,
    mode,
    previewDiff: previewDiff === true,
    certificate: typeof certificate === 'string' ? certificate : undefined,
  };
}

export function loadSettings() {
  return validateSettings(
    JSON.parse(readFileSync('.local/settings.json', 'utf8')),
  );
}

// The marker only blocks conflicting deployments. A stale file must never
// turn an ordinary deploy into an instruction to delete resources.
export function operation(
  action: string | undefined,
  command: string,
  account: string,
) {
  const path = '.local/shutdown.json';
  if (action === 'retire' || action === 'offline') {
    if (command === 'diff') return action;
    const pending = JSON.parse(readFileSync(path, 'utf8'));
    if (
      command !== 'deploy' ||
      pending.account !== account ||
      pending.phase !== action ||
      !pending.archive?.postgres ||
      !pending.archive.redis
    ) {
      throw new Error('Missing verified shutdown record');
    }
    return action;
  }
  if (existsSync(path)) throw new Error('Finish aws:down before deploying');
  if (action === 'web-plan' && command === 'diff') return action;
  if (action) throw new Error('Invalid SST operation');
  return 'normal';
}

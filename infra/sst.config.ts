/// <reference path="./.sst/platform/config.d.ts" />

export default $config({
  app(input) {
    if (input.stage !== 'production') {
      throw new Error('Only the production stage is supported');
    }
    return {
      name: 'vozzify',
      home: 'aws',
      protect: true,
      removal: 'retain',
      providers: {
        aws: { region: 'sa-east-1', version: '7.20.0' },
        random: '4.18.2',
      },
    };
  },
  async run() {
    const { env } = await import('node:process');
    const { loadSettings, operation } = await import('./settings');
    const settings = loadSettings();
    const { accountId } = await aws.getCallerIdentity();
    if (accountId !== settings.account) throw new Error('Wrong AWS account');
    const action = operation(env.VOZZIFY_SST_ACTION, $cli.command, accountId);
    const { createHosts } = await import('./compute');
    const { createPasswords } = await import('./credentials');
    const { createBackups } = await import('./backups');
    const { createAlerts } = await import('./alerts');
    const secrets = createPasswords();
    const bucket = createBackups(action === 'offline');
    const alerts = createAlerts(settings.alerts);
    const retained = { bucket: bucket.id, topic: alerts.arn };
    if (action === 'offline') return retained;
    const retiring = action === 'retire';
    const hosts = createHosts(
      settings.sshIp,
      !retiring && settings.mode === 'public',
      !retiring,
    );
    const result = { ...hosts, ...retained };
    if (retiring) return result;
    const { createMonitor } = await import('./monitor');
    createMonitor(bucket, alerts);
    const previewDiff =
      $cli.command === 'diff' &&
      (settings.previewDiff || action === 'web-plan');
    if (settings.mode === 'restore' && !previewDiff) return result;
    const { createNetwork } = await import('./network');
    const { createWeb } = await import('./web');
    const web = createWeb({
      ...createNetwork(hosts.apiIp),
      apiIp: hosts.apiIp,
      redisPassword: secrets.redisPassword,
      revalidateSecret: secrets.revalidateSecret,
      domainCertificate:
        settings.mode === 'public' ? settings.certificate : undefined,
    });
    return { ...result, web: web.url };
  },
});

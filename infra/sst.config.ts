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
    const { loadSettings, operation, needsCloudFront } = await import(
      './settings'
    );
    const settings = loadSettings();
    const { accountId } = await aws.getCallerIdentity();
    if (accountId !== settings.account) throw new Error('Wrong AWS account');
    const action = operation(env.VOZZIFY_SST_ACTION, $cli.command, accountId);
    const { createHosts } = await import('./compute');
    const { createPasswords, parameter } = await import('./credentials');
    const { createBackups } = await import('./backups');
    const { createAlerts } = await import('./alerts');
    const secrets = createPasswords();
    const bucket = createBackups(action === 'offline');
    const alerts = createAlerts(settings.alerts);
    const { createLogging } = await import('./logging');
    createLogging({
      active: action !== 'offline' && action !== 'retire',
      alarms: settings.mode === 'public' && env.VOZZIFY_PREPARE_LOGS !== '1',
      topic: alerts,
      parameter,
    });
    const { createDelivery } = await import('./delivery');
    const live = action === 'normal' && settings.mode === 'public';
    const delivery = createDelivery({
      accountId,
      active: live && settings.webHosting === 'lightsail',
      parameter,
    });
    const retained = { bucket: bucket.id, topic: alerts.arn, ...delivery };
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
    if (!needsCloudFront(settings, $cli.command, action)) return result;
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

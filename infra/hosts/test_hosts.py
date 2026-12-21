"""Offline checks. Only Compose config is executed, no daemon or host mutation."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import settings


ROOT = Path(__file__).resolve().parent


def sample(role):
    api = '172.26.4.25'
    data = '172.26.4.11'
    return dict(
        HOST_ROLE=role,
        PRIVATE_IP=api if role == 'api' else data,
        API_IP=api,
        DATA_IP=data,
        VPC_CIDR='172.31.0.0/16',
        RESTORE_CLIENT_IP='100.77.41.25',
        REDIS_PASSWORD='a' * 64,
        WEB_REDIS_PASSWORD='b' * 64,
        SONIC_PASSWORD='c' * 64,
        POSTGRES_PASSWORD='d' * 64,
        POSTGRES_USER='vozzify',
        POSTGRES_DB='vozzify',
        REVALIDATE_SECRET='e' * 64,
    )


def write_env(values):
    path = Path('.env')
    path.write_text(''.join(f'{k}={v}\n' for k, v in values.items()))
    path.chmod(0o600)


def compose(role, *opts):
    result = subprocess.run(
        ['docker', 'compose', '-f', f'{role}.yaml', *opts, 'config', '--format', 'json'],
        env={'PATH': os.environ['PATH'], 'HOME': str(Path.cwd())},
        capture_output=True, text=True, check=True,
    )
    return json.loads(result.stdout)['services']


class Hosts(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(directory.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(directory.name)
        self.addCleanup(setattr, settings, 'STATE', settings.STATE)
        settings.STATE = Path('private')
        for filename in ('api.yaml', 'data.yaml', 'integrations.env.example'):
            shutil.copy(ROOT / filename, '.')

    def test_invalid_addresses_credentials_and_permissions_fail_closed(self):
        for key, value in (
            ('VPC_CIDR', '0.0.0.0/0'), ('VPC_CIDR', '172.31.0.11/16'),
            ('API_IP', '51.1.2.3'), ('PRIVATE_IP', '172.26.4.11'),
            ('POSTGRES_PASSWORD', 'with@$symbols'), ('HOST_ROLE', 'worker'),
        ):
            with self.subTest(key=key), self.assertRaises(SystemExit):
                settings.validate(sample('api') | {key: value})
        with self.assertRaises(SystemExit):
            settings.validate(sample('data') | {'RESTORE_CLIENT_IP': '127.0.0.1'})
        write_env(sample('api'))
        Path('.env').chmod(0o644)
        with self.assertRaises(SystemExit):
            settings.read_env(Path('.env'))

    def test_ingress_scope(self):
        api = sample('api')
        data = sample('data')
        private = settings.ingress(api, False)
        self.assertIn('hook prerouting priority -150', private)
        self.assertIn('ip saddr 172.31.0.0/16 ip daddr 172.26.4.25 tcp dport { 3333, 6380 } return', private)
        self.assertNotIn('tcp dport { 80, 443 } return', private)
        self.assertIn('tcp dport { 80, 443 } return', settings.ingress(api, True))
        guard = settings.ingress(data, True)
        self.assertIn('ip saddr 172.26.4.25 ip daddr 172.26.4.11 tcp dport { 5432, 6379, 1491 } return', guard)
        self.assertIn('iifname "tailscale0" ip saddr 100.77.41.25 ip daddr 100.64.0.0/10 tcp dport 5432 return', guard)
        self.assertNotIn('tcp dport { 80, 443 } return', guard)
        self.assertNotIn('tailscale0', settings.ingress(data | {'RESTORE_CLIENT_IP': ''}, False))
        for policy in (guard, private):
            self.assertIn('tcp dport { 80, 443, 1491, 3333, 5432, 6379, 6380 } counter drop', policy)

    def test_data_stack(self):
        data = sample('data')
        write_env(data)
        settings.validate(data)
        settings.prepare(data)
        before = (settings.STATE / 'postgres-password').stat().st_ino
        settings.prepare(data)
        self.assertEqual(before, (settings.STATE / 'postgres-password').stat().st_ino)
        self.assertEqual(settings.STATE.stat().st_mode & 0o777, 0o700)
        self.assertIn('noeviction', (settings.STATE / 'redis.conf').read_text())
        self.assertIn(data['SONIC_PASSWORD'], (settings.STATE / 'sonic.toml').read_text())
        services = compose('data')
        self.assertEqual(set(services), {'postgres', 'redis', 'sonic'})
        for name, port in [('postgres', '5432'), ('redis', '6379'), ('sonic', '1491')]:
            config = services[name]
            self.assertEqual(config['ports'][0]['host_ip'], data['DATA_IP'])
            self.assertEqual(config['ports'][0]['published'], port)
            self.assertTrue(config['volumes'])
            self.assertTrue(config['secrets'])
            self.assertNotIn(data['POSTGRES_PASSWORD'], str(config))
        with self.assertRaises(SystemExit):
            settings.prepare(sample('api'))

    def test_only_cache_prepared_before_restore(self):
        api = sample('api')
        write_env(api)
        settings.validate(api)
        settings.prepare(api)
        conf = (settings.STATE / 'redis.conf').read_text()
        self.assertIn('maxmemory-policy volatile-lru', conf)
        self.assertIn(api['WEB_REDIS_PASSWORD'], conf)
        self.assertNotIn(api['REDIS_PASSWORD'], conf)
        self.assertEqual(set(compose('api')), {'web-redis'})
        with self.assertRaises(SystemExit):
            settings.check_integrations(api | {'API_IMAGE': 'ghcr.io/theryston/vozzify/api:latest'})

    def test_activation_and_public_are_separate(self):
        api = sample('api') | {'API_IMAGE': 'ghcr.io/theryston/vozzify/api@sha256:' + 'a' * 64}
        write_env(api)
        with self.assertRaises(SystemExit):
            settings.check_integrations(api)
        path = Path('integrations.env')
        path.write_text('BETTER_AUTH_SECRET=incomplete\n')
        path.chmod(0o600)
        with self.assertRaises(SystemExit):
            settings.check_integrations(api)
        token = 'dummy$KEY-keep-literal' * 2
        path.write_text(''.join(line + token + '\n' for line in
                                Path('integrations.env.example').read_text().splitlines()
                                if line.endswith('=')))
        settings.check_integrations(api)
        private = compose('api', '--profile', 'runtime')
        self.assertEqual(set(private), {'api', 'web-redis'})
        for service in private.values():
            self.assertEqual(service['ports'][0]['host_ip'], api['PRIVATE_IP'])
        self.assertEqual(private['api']['environment']['BETTER_AUTH_SECRET'].replace('$$', '$'), token)
        self.assertEqual(private['api']['image'], api['API_IMAGE'])
        self.assertEqual(private['api']['ports'][0]['published'], '3333')
        self.assertEqual(private['web-redis']['ports'][0]['published'], '6380')
        public = compose('api', '--profile', '*')
        self.assertEqual({port['published'] for port in public['caddy']['ports']}, {'80', '443'})
        path.write_text(path.read_text() + 'NODE_OPTIONS=unsupported\n')
        with self.assertRaises(SystemExit):
            settings.check_integrations(api)

    def test_entry_points_parse(self):
        for path in ROOT.glob('*.sh'):
            subprocess.run(['bash', '-n', path], check=True)


if __name__ == '__main__':
    unittest.main()

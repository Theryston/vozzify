"""Read operators' input without executing shell fragments or printing secrets."""

import ipaddress
import os
from pathlib import Path
import re
import sys

STATE = Path('/etc/vozzify')
IMAGE = r'ghcr\.io/theryston/vozzify/api@sha256:[a-f0-9]{64}'
NETWORKS = tuple(ipaddress.ip_network(net) for net in (
    '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16',
))


def require(condition, description):
    if not condition:
        raise SystemExit(f'Invalid or missing {description}')


def read_env(path):
    require(path.is_file() and not path.is_symlink(), path.name)
    stat = path.stat()
    require(stat.st_uid == os.geteuid() and not stat.st_mode & 0o077,
            f'owner or permissions on {path.name}')
    values = {}
    for line in path.read_text().splitlines():
        if not line or line.startswith('#'):
            continue
        key, separator, value = line.partition('=')
        require(separator and re.fullmatch('[A-Z][A-Z_0-9]*', key)
                and key not in values, f'key in {path.name}')
        values[key] = value
    return values


def validate(settings):
    role = settings.get('HOST_ROLE')
    require(role in ('api', 'data'), 'HOST_ROLE')
    for key in ('API_IP', 'DATA_IP', 'PRIVATE_IP'):
        try:
            address = ipaddress.IPv4Address(settings.get(key))
        except ValueError:
            raise SystemExit(f'Invalid {key}') from None
        require(any(address in network for network in NETWORKS), key)
    require(settings['API_IP'] != settings['DATA_IP'], 'distinct instance IPs')
    require(settings['PRIVATE_IP'] == settings[f'{role.upper()}_IP'], 'PRIVATE_IP')
    require(settings.get('POSTGRES_USER') == settings.get('POSTGRES_DB') == 'vozzify',
            'PostgreSQL identifiers')
    keys = ['POSTGRES_PASSWORD', 'REDIS_PASSWORD', 'SONIC_PASSWORD']
    if role == 'api':
        keys.append('WEB_REDIS_PASSWORD')
        try:
            network = ipaddress.IPv4Network(settings.get('VPC_CIDR'))
        except ValueError:
            raise SystemExit('Invalid VPC_CIDR') from None
        require(any(network.subnet_of(parent) for parent in NETWORKS), 'VPC_CIDR')
        require(str(network) == settings['VPC_CIDR'], 'canonical VPC_CIDR')
        require(re.fullmatch(r'[a-zA-Z0-9_+/=-]{32,}', settings.get('REVALIDATE_SECRET', '')),
                'REVALIDATE_SECRET')
    else:
        for name in ('RESTORE_CLIENT_IP', 'METABASE_CLIENT_IP'):
            if not settings.get(name):
                continue
            try:
                client = ipaddress.IPv4Address(settings[name])
            except ValueError:
                raise SystemExit(f'Invalid {name}') from None
            require(client in ipaddress.ip_network('100.64.0.0/10'), name)
    for key in keys:
        require(re.fullmatch(r'[a-zA-Z0-9_-]{32,}', settings.get(key, '')), key)


def check_integrations(settings):
    require(settings['HOST_ROLE'] == 'api', 'API host')
    require(re.fullmatch(IMAGE, settings.get('API_IMAGE', '')), 'pinned API_IMAGE')
    provided = read_env(Path('integrations.env'))
    example = Path('integrations.env.example').read_text()
    required, _ = example.split('# Include the R2 endpoint')
    allowed = set(re.findall('^([A-Z_0-9]+)=', example, re.M))
    require(provided.keys() <= allowed, 'integration names')
    for key in set(re.findall('^([A-Z_0-9]+)=', required, re.M)) | provided.keys():
        require(provided.get(key, '').strip(), key)
    require(len(provided['BETTER_AUTH_SECRET']) >= 32, 'BETTER_AUTH_SECRET')
    require(len(provided['MUSIC_CATALOG_API_KEY']) >= 32, 'MUSIC_CATALOG_API_KEY')


def ingress(settings, public):
    """Drop disallowed traffic before DNAT, including IPv6 and Docker-published ports."""
    own = settings['PRIVATE_IP']
    rules = [
        'add table inet vozzify',
        'flush table inet vozzify',
        'table inet vozzify {',
        '  chain ingress {',
        '    type filter hook prerouting priority -150; policy accept;',
        '    iifname "lo" return',
        '    iifname "docker0" return',
        '    iifname "br-*" return',
    ]
    if settings['HOST_ROLE'] == 'data':
        peer = settings['API_IP']
        rules.append(f'    ip saddr {peer} ip daddr {own} tcp dport {{ 5432, 6379, 1491 }} return')
        if settings.get('RESTORE_CLIENT_IP'):
            client = settings['RESTORE_CLIENT_IP']
            rules.append(f'    iifname "tailscale0" ip saddr {client} ip daddr 100.64.0.0/10 tcp dport 5432 return')
        if settings.get('METABASE_CLIENT_IP'):
            client = settings['METABASE_CLIENT_IP']
            rules.append(f'    iifname "tailscale0" ip saddr {client} ip daddr 100.64.0.0/10 tcp dport 5436 return')
            rules.append('    tcp dport 5436 counter drop')
    else:
        network = settings['VPC_CIDR']
        rules.append(f'    ip saddr {network} ip daddr {own} tcp dport {{ 3333, 6380 }} return')
        if public:
            rules.append(f'    ip daddr {own} tcp dport {{ 80, 443 }} return')
    rules.extend([
        '    iifname "tailscale*" counter drop',
        '    tcp dport { 80, 443, 1491, 3333, 5432, 6379, 6380 } counter drop',
        '    udp dport 443 counter drop',
        '  }',
        '  chain egress {',
        '    type filter hook output priority -150; policy accept;',
        '    oifname "tailscale*" ct state new counter drop',
        '  }',
        '}',
    ])
    return '\n'.join(rules) + '\n'


def write_file(name, body, mode):
    dest = STATE / name
    if dest.exists() and dest.read_text() == body:
        dest.chmod(mode)
        return
    tmp = STATE / f'.{name}.new'
    tmp.write_text(body)
    tmp.chmod(mode)
    tmp.replace(dest)


def prepare(settings):
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    STATE.chmod(0o700)
    role = settings['HOST_ROLE']
    role_file = STATE / 'role'
    require(not role_file.exists() or role_file.read_text() == role, 'unchanged host role')
    write_file('role', role, 0o600)
    write_file('ingress.nft', ingress(settings, (STATE / 'public').exists()), 0o600)
    # Docker bind mounts do not remap UIDs. The host directory is root-only.
    if role == 'data':
        write_file('postgres-password', settings['POSTGRES_PASSWORD'] + '\n', 0o444)
        write_file('sonic.toml', (
            '[channel]\ninet = "0.0.0.0:1491"\n'
            f'auth_password = "{settings["SONIC_PASSWORD"]}"\n'
            '[store.kv]\npath = "/var/lib/sonic/store/kv/"\n'
            '[store.fst]\npath = "/var/lib/sonic/store/fst/"\n'
        ), 0o444)
        password = settings['REDIS_PASSWORD']
        policy = 'maxmemory-policy noeviction'
    else:
        password = settings['WEB_REDIS_PASSWORD']
        # Reserve memory for FFmpeg and the API on the 1 GB instance.
        policy = 'maxmemory 96mb\nmaxmemory-policy volatile-lru'
    write_file('redis.conf', (
        f'requirepass {password}\n{policy}\ndir /data\n'
        'appendonly yes\nappendfsync everysec\n'
    ), 0o444)


if __name__ == '__main__':
    env = read_env(Path('.env'))
    validate(env)
    if sys.argv[1] == 'prepare':
        prepare(env)
    elif sys.argv[1] == 'activate':
        check_integrations(env)
    elif sys.argv[1] != 'validate':
        raise SystemExit('Expected validate, prepare or activate')

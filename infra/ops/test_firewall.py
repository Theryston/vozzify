"""Pass SST's planned public firewall through the offline readiness verifier."""
import json
import subprocess
import unittest
from unittest.mock import patch

import verify

CONFIG = {"mode": "public", "sshIp": "192.0.2.42"}
# https://www.cloudflare.com/ips-v4, reviewed 2026-12-21.
OFFICIAL = set("""
173.245.48.0/20 103.21.244.0/22 103.22.200.0/22 103.31.4.0/22 141.101.64.0/18
108.162.192.0/18 190.93.240.0/20 188.114.96.0/20 197.234.240.0/22 198.41.128.0/17
162.158.0.0/15 104.16.0.0/13 104.24.0.0/14 172.64.0.0/13 131.0.72.0/22
""".split())


class PublicFirewall(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        script = """
          import { createHosts } from './compute.ts';
          const rules = {};
          globalThis.$cli = { paths: { root: process.cwd() } };
          const stub = class {};
          globalThis.aws = { lightsail: {
            Instance: stub, StaticIp: stub, StaticIpAttachment: stub,
            InstancePublicPorts: class {
              constructor(name, args) { rules[name] = args.portInfos; }
            },
          } };
          createHosts('192.0.2.42', true);
          console.log(JSON.stringify(rules));
        """
        data = subprocess.check_output(["node", "--input-type=module", "-e", script], cwd=verify.ROOT)
        cls.rules = json.loads(data)

    def test_only_cloudflare_can_access_http_and_https(self):
        ssh, http, https = self.rules["ApiFirewall"]
        self.assertEqual(self.rules["DataFirewall"], [ssh])
        self.assertEqual(ssh["cidrs"], ["192.0.2.42/32"])
        self.assertEqual(ssh["fromPort"], 22)
        for port, rule in [(80, http), (443, https)]:
            self.assertEqual(rule["fromPort"], port)
            self.assertCountEqual(rule["cidrs"], OFFICIAL)
            self.assertFalse(rule["ipv6Cidrs"])
        self.assertLessEqual(sum(len(rule["cidrs"]) for rule in (ssh, http, https)), 60)
        ports = [p | dict(state="open", cidrs=p["cidrs"][::-1]) for p in (ssh, http, https)]
        with patch.object(verify, "aws", return_value={"portStates": ports}):
            verify.firewall("api", CONFIG)

    def test_verifier_denies_broader_sources_and_incomplete_lists(self):
        ports = [p | dict(state="open") for p in self.rules["ApiFirewall"]]
        for change in ({"cidrs": ["0.0.0.0/0"]}, {"ipv6Cidrs": ["::/0"]},
                       {"cidrs": sorted(OFFICIAL)[1:]}, {"cidrs": [*OFFICIAL, "192.0.2.42/32"]}):
            with self.subTest(change=change), self.assertRaises(SystemExit):
                wrong = [*ports[:2], ports[2] | change]
                with patch.object(verify, "aws", return_value={"portStates": wrong}):
                    verify.firewall("api", CONFIG)


if __name__ == "__main__":
    unittest.main()

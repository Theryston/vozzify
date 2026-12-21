"""Pin, isolate and release the site alongside a running API."""
from contextlib import nullcontext
import json
import os
import subprocess
import sys
import unittest
from unittest.mock import call, patch

import control
import lifecycle
import verify
import web_host

DIGEST = "sha256:" + "a" * 64
WEB = web_host.IMAGE + "@" + DIGEST


class WebHost(unittest.TestCase):
    def test_releases_verify_only_the_services_running_on_the_host(self):
        cfg = {"mode": "public", "webHosting": "lightsail"}
        checks = verify.readiness("api", cfg)
        subprocess.run(["bash", "-n", "-c", checks], check=True)
        self.assertIn("check_container caddy running", checks)
        self.assertIn("check_container web healthy", checks)
        for role, config in (("api", cfg | {"webHosting": "cloudfront"}),
                             ("api", cfg | {"mode": "restore"}), ("data", cfg)):
            self.assertNotIn("check_container web healthy", verify.readiness(role, config))

    def test_internal_routes_and_restricted_environment(self):
        env = {"PATH": os.environ["PATH"], "WEB_IMAGE": WEB, "PRIVATE_IP": "172.26.0.23",
               "DATA_IP": "172.26.0.22", "POSTGRES_USER": "fixture", "POSTGRES_DB": "fixture",
               "POSTGRES_PASSWORD": "pg", "WEB_REDIS_PASSWORD": "cache", "REDIS_PASSWORD": "queue",
               "SONIC_PASSWORD": "sonic", "REVALIDATE_SECRET": "test"}
        result = subprocess.check_output([
            "docker", "compose", "-f", "api.yaml", "--profile", "web", "config", "--format", "json",
        ], env=env, cwd=web_host.ROOT / "hosts")
        services = json.loads(result)["services"]
        self.assertEqual(set(services), {"web", "web-redis"})
        web = services["web"]
        self.assertEqual(web["image"], WEB)
        self.assertNotIn("ports", web)
        self.assertEqual(int(web["mem_limit"]), 384 * (1 << 20))
        self.assertEqual(web["environment"]["CACHE_REDIS_URL"], "redis://:cache@web-redis:6379")
        self.assertEqual(web["environment"]["API_URL"], "http://api:3333")
        self.assertNotIn("DATABASE_URL", web["environment"])

    def test_immutable_release_and_caddy_reload(self):
        with patch.object(web_host, "remote") as remote:
            for image in ("other@" + DIGEST, web_host.IMAGE + ":latest", WEB + "; echo unsafe"):
                with self.assertRaises(ValueError):
                    web_host.start("ssh", image)
            remote.assert_not_called()
            web_host.start("ssh", WEB)
            web_host.proxy("ssh")
        start, reload = remote.call_args_list
        for command in (start, reload):
            subprocess.run(["bash", "-n", "-c", command.args[1]], check=True)
            self.assertIn("restore-review", command.args[1])
        self.assertIn("--no-deps --wait", start.args[1])
        self.assertIn("caddy reload", reload.args[1])
        self.assertIn(b"reverse_proxy api:3333", reload.kwargs["input"])
        self.assertIn(b"reverse_proxy web:3000", reload.kwargs["input"])

    def test_deploy_restarts_web_before_exposing_site(self):
        config = {"mode": "public", "webHosting": "lightsail"}
        self.enterContext(patch.object(lifecycle, "outputs", return_value={"apiIp": "172.26.0.23"}))
        self.enterContext(patch.object(lifecycle.Path, "exists", return_value=True))
        self.enterContext(patch.object(lifecycle, "release_mode", return_value="release"))
        self.enterContext(patch.object(lifecycle, "connection", side_effect=nullcontext))
        self.enterContext(patch.object(control, "sst"))
        self.enterContext(patch.object(control, "write_json"))
        actions = self.enterContext(patch.object(lifecycle, "run"))
        self.enterContext(patch.object(web_host, "start", side_effect=lambda *args: actions("web", *args)))
        self.enterContext(patch.object(web_host, "proxy", side_effect=lambda *args: actions("proxy", *args)))
        with patch.object(sys, "argv", ["cli", "deploy", "--digest", DIGEST, "--web-digest", DIGEST]):
            lifecycle.deploy(config, lifecycle.arguments())
        self.assertEqual(actions.call_args_list[-4:], [
            call("web", "api", WEB), call("proxy", "api"), call("release", "public"), call("verify"),
        ])

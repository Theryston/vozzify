"""Synthetic fixtures only. The shipper must not copy untrusted log contents."""

import json
import unittest

from sanitize import sanitize


class SanitizeTests(unittest.TestCase):
    def test_worker_reports_the_failure_class_without_job_or_recipient(self):
        line = json.dumps({
            "level": "error",
            "message": "Email delivery failed (job 873): ECONNRESET name@example.test",
            "context": "EmailProcessor",
            "stack": "postgres://bob:password@db/vozzify",
            "trace": ["Authorization: Bearer hidden"],
            "time": "wrong",
            "service": "spoofed",
        })
        self.assertEqual(sanitize("api", line), {
            "message": "email delivery failed", "level": "error",
            "context": "EmailProcessor", "code": "ECONNRESET",
        })

    def test_proxy_keeps_only_method_status_and_fixed_diagnostic(self):
        line = json.dumps({
            "level": "error", "msg": "dial tcp 10.1.2.3:3333: connection refused",
            "request": {
                "uri": "/v1/users/bob?token=secret", "method": "POST",
                "headers": {"Cookie": ["session=secret"], "X-Real-IP": ["192.0.2.5"]},
            },
            "resp_headers": {"Set-Cookie": ["session=secret"]}, "status": 502,
        })
        self.assertEqual(sanitize("caddy", line), {
            "level": "error", "message": "connection refused", "method": "POST", "status": "502",
        })

    def test_never_forwards_raw_sql_or_postgres_parameters(self):
        error = "2026-12-21 UTC [301] ERROR:  duplicate key violates constraint user_email_key"
        self.assertEqual(sanitize("postgres", error), {"message": "duplicate key", "level": "error"})
        for label in ("QUERY", "STATEMENT", "DETAIL", "CONTEXT", "HINT"):
            line = f"2026-12-21 UTC [301] {label}: SELECT 'ERROR', 'user@example.test'"
            self.assertIsNone(sanitize("postgres", line))
        self.assertIsNone(sanitize("postgres", "WHERE secret = 'private-value'"))
        line = json.dumps({
            "message": "Failed query: select * from accounts where id = $1\nparams: secret",
            "level": "error", "context": "AllExceptionsFilter",
        })
        self.assertEqual(sanitize("api", line)["message"], "failed query")

    def test_unknown_errors_keep_severity_but_no_free_text(self):
        lines = (
            "ERROR Alice Example, +55 11 98989-0000, private@example.test",
            "error: redis://:password@192.0.2.1, Cookie: abc, token=secret",
            '{"level":"error","message":"secret","context":"user@example.test"}',
            '{"level":"error","message":{"password":"abc"},"context":[],"status":"secret"}',
            '{"level":"error","message":"private' + "x" * 9000,
        )
        for line in lines:
            with self.subTest(size=len(line)):
                self.assertEqual(sanitize("api", line), {"message": "Details withheld", "level": "error"})

    def test_drops_noise_without_hiding_readiness_failures(self):
        for line in ("", "   at private.file.ts:55", "non-diagnostic output",
                     '{"level":"debug","message":"request failed"}',
                     '{"context":"RouterExplorer","level":"log","message":"Mapped route"}',
                     '{"status":200,"request":{"uri":"/v1/health/ready?check=1"}}',
                     '{"url":"/robots.txt","statusCode":200}'):
            self.assertIsNone(sanitize("api", line))
        failure = '{"request":{"uri":"/v1/health/ready"},"status":503}'
        self.assertEqual(sanitize("caddy", failure), {
            "message": "HTTP response", "level": "error", "status": "503",
        })
        missing = '{"level":"info","request":{"uri":"/v1/health/ready"},"status":404}'
        self.assertEqual(sanitize("caddy", missing)["level"], "warn")

    def test_keeps_useful_events_across_services(self):
        for service, line, message, level in (
            ("api", '{"level":"log","message":"Revalidated 12 web cache tag(s)"}', "revalidated", "info"),
            ("web", "⨯ TypeError: fetch failed (https://example.test?secret=abc)", "fetch failed", "error"),
            ("redis-api", "1:M ... * Background saving started by pid 100", "background saving started", "info"),
            ("redis-web", "1:M ... * Ready to accept connections tcp", "ready to accept connections", "info"),
            ("sonic", "[INFO] Listening on 0.0.0.0:1491", "listening on", "info"),
            ("backup", "Verified hourly/2026-12-21T00-00-00Z.dump (42 bytes)", "Verified hourly backup", "info"),
            ("backup", "Verified daily/2026-12-21.dump (42 bytes)", "Verified daily backup", "info"),
            ("backup", "S3 upload of hourly/private.dump failed", "S3 upload", "error"),
            ("system-data", "WARNING: no space left on /private/path", "no space left", "warn"),
            ("system-api", "docker.service: Failed with result 'exit-code'.", "failed with result", "error"),
        ):
            with self.subTest(service=service, message=message):
                event = sanitize(service, line)
                self.assertEqual((event["message"], event["level"]), (message, level))

    def test_malformed_or_unexpected_json_is_bounded(self):
        for line in ('{"level":{},"msg":[],"request":{"method":[]},"status":{}}',
                     '{"x":' + "[" * 2500, '{"x":' + "7" * 6000 + "}", '{"msg":"\ud800"}'):
            self.assertIsNone(sanitize("web", line))


if __name__ == "__main__":
    unittest.main()

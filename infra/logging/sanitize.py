"""Summarize service logs before they leave the host. Never copy free text."""

import json
import re


# Exceptions can contain SQL, credentials or private records even in a JSON
# message field. Export only fixed diagnostics, never the text after a match.
DIAGNOSTICS = (
    "too many clients", "remaining connection slots", "connection limit",
    "password authentication failed", "authentication failed", "permission denied",
    "no pg_hba.conf entry", "duplicate key", "foreign key constraint",
    "violates not-null constraint", "deadlock detected", "statement timeout",
    "database system is ready", "database system is shut down", "checkpoint complete",
    "checkpoint starting", "failed query", "query failed", "syntax error",
    "connection refused", "connection reset", "connection closed", "broken pipe",
    "no space left", "out of memory", "memory limit", "too many open files",
    "connection error", "read failed", "write failed", "lock failed", "deprecated",
    "certificate expired", "certificate obtained", "renewing certificate",
    "tls handshake", "context deadline exceeded", "timed out", "timeout",
    "upstream roundtrip", "serving initial configuration", "server running",
    "background saving terminated with success", "background saving started",
    "db saved on disk", "ready to accept connections", "server initialized",
    "append only file", "received sigterm", "shutting down", "API listening",
    "listening on", "Nest application successfully started", "Next.js", "ready in",
    "readiness check", "session lookup failed", "rate limiting disabled",
    "email delivery failed", "sent email", "invalid job payload", "revalidated",
    "home revalidation failed", "could not schedule", "could not enqueue",
    "music catalog search unavailable", "music catalog search verified",
    "connected to the music catalog", "lost the music catalog connection",
    "music catalog socket error", "music catalog liveness check", "sonic index delivery failed",
    "note detection", "track association delivery failed", "processing failed",
    "was not imported", "could not store the avatar", "fetch failed",
    "sitemap", "local backup I/O failure", "pg_dump", "archive validation",
    "S3 upload", "unexpected S3 checksum", "failed with result", "deactivated successfully",
)
MATCHES = tuple((item.lower(), item) for item in DIAGNOSTICS)
ERROR_CODE = re.compile(
    r"\b(ECONNREFUSED|ECONNRESET|ETIMEDOUT|ENOENT|ENOTFOUND|EAI_AGAIN|EPIPE|"
    r"EACCES|ENOSPC|ENOMEM|EADDRINUSE|ERR_INVALID_URL|TypeError|ReferenceError|"
    r"RangeError|SyntaxError|AccessDenied|OOM|WRONGPASS|NOAUTH)\b"
)
CONTEXTS = frozenset("""
    Auth Bootstrap Migrate MusicCatalogClient Queue Redis SonicService Worker
    AllExceptionsFilter AuthGuard CacheService EmailProcessor EventsService
    FavoriteWritesService FollowWritesService HealthService HomeFeedProcessor
    HomeFeedService HomeService PersonalHomeProcessor PriceChangeReconcileService
    PriceChangesService PrivateTrackDeletionService PrivateTrackIdentificationQueue
    PrivateTrackLyricsService PrivateTrackWorkflowService PrivateTracksService
    ProfileVisibilityService RedisThrottlerStorage SearchIndexService SearchService
    StreakReminderService TrackAssociationProcessor TrackAssociationService
    TrackAudioService TrackCoverRepairService TrackCoverService TrackJobRunnerService
    TrackMetadataImportService TrackMetadataService TrackMp3Processor
    TrackNoteDetectionService TrackPipelineService TrackSearchIndexProcessor
    TrackSearchIndexService TrackVideoService UsersService WebRevalidationProcessor
""".split())
LEVELS = {
    "error": "error", "fatal": "error", "panic": "error", "critical": "error",
    "warn": "warn", "warning": "warn", "debug": "debug", "verbose": "debug",
    "log": "info", "info": "info",
}
FAILURE = re.compile(r"\b(?:fatal|error|panic|failed|exception|failure|timeout|denied|refused)\b")


def _record(line):
    if line.startswith("{"):
        try:
            return json.loads(line)
        except (ValueError, RecursionError):
            # Docker can split large messages in the middle of a JSON object.
            pass
    return {}


def _request(record):
    request = record.get("request")
    if not isinstance(request, dict):
        request = record
    status = record.get("status", record.get("statusCode"))
    fields = {}
    if isinstance(status, int) and 100 <= status < 600:
        fields["status"] = str(status)
    if request.get("method") in ("GET", "HEAD", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"):
        fields["method"] = request["method"]
    return fields, request.get("uri", request.get("url"))


def _level(record, lower, status, code):
    if status.startswith("5"):
        return "error"
    value = record.get("level")
    explicit = LEVELS.get(value.lower()) if isinstance(value, str) else None
    if status.startswith("4"):
        return "error" if explicit == "error" else "warn"
    if explicit:
        return explicit
    if code or FAILURE.search(lower):
        return "error"
    if re.search(r"\bwarn(?:ing)?\b", lower):
        return "warn"
    return "info"


def _diagnosis(service, lower):
    if service == "backup":
        for cadence in ("hourly", "daily"):
            if lower.startswith(f"verified {cadence}/"):
                return f"Verified {cadence} backup"
    return next((item for key, item in MATCHES if key in lower), None)


def sanitize(service: str, line: str) -> dict[str, str] | None:
    line = line[:8192].strip()
    if not line or line.startswith(("at ", "Traceback ", 'File "')):
        return None
    if service == "postgres" and re.search(r"\b(?:DETAIL|STATEMENT|CONTEXT|HINT|QUERY):", line):
        return None
    record = _record(line)
    text = record.get("message", record.get("msg", line if not record else ""))
    text = text if isinstance(text, str) else ""
    lower = text.lower()
    fields, uri = _request(record)
    code = ERROR_CODE.search(text)
    level = _level(record, lower, fields.get("status", ""), code)
    context = record.get("context")
    if isinstance(context, str) and context in CONTEXTS:
        fields["context"] = context
    if code:
        fields["code"] = code.group()
    if level == "debug":
        return None
    if level == "info":
        if context in ("RouterExplorer", "RoutesResolver", "InstanceLoader"):
            return None
        if isinstance(uri, str) and uri.partition("?")[0] in ("/v1/health/ready", "/robots.txt"):
            return None
    message = _diagnosis(service, lower)
    if not message and level == "info" and not fields:
        return None
    if not message:
        message = fields.get("code") or ("HTTP response" if "status" in fields else "Details withheld")
    if service in ("system-api", "system-data"):
        unit = record.get("unit")
        if unit in ("docker.service", "vozzify-ingress.service", "tailscaled.service"):
            fields["unit"] = unit
        if unit == "tailscaled.service" and "logtail" in lower and "failed" in lower:
            message = "Tailscale log upload failed"
    return {"message": message, "level": level, **fields}

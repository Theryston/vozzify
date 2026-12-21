#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."

work=$(mktemp -d)
export COMPOSE_PROJECT_NAME="vozzify-backup-fixture-$$-$RANDOM"
fixture="$PWD/tests/fixture.yaml"
compose=(docker compose -f "$fixture")
cleanup() {
  "${compose[@]}" down --volumes
  rm -f -- "$work/snapshot.dump" "$work/truncated.dump"
  rmdir "$work"
}
trap cleanup EXIT

"${compose[@]}" up -d --wait --pull never
"${compose[@]}" exec -T postgres psql -X -v ON_ERROR_STOP=1 -U backup_fixture -d fixture <<'SQL'
CREATE TABLE users (id integer primary key);
CREATE TABLE tracks (user_id integer references users);
INSERT INTO users VALUES (1), (2);
INSERT INTO tracks SELECT 1 FROM generate_series(1, 50000);
SQL
python3 -B backup.py snapshot "$work/snapshot.dump" --compose "$fixture"
python3 -B drill.py "$work/snapshot.dump" | grep -F '2 users and 50000 tracks'
head -c 100 "$work/snapshot.dump" > "$work/truncated.dump"
if python3 -B drill.py "$work/truncated.dump"; then
  echo "Unexpected restore success for a truncated archive" >&2
  exit 1
fi
echo "PostgreSQL backup round trip passed"

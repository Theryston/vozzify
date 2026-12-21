#!/usr/bin/env bash
# Run the production stage and swap SQL only in a disposable, isolated container.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
work=$(mktemp -d)
pgid=
cleanup() {
  if [[ -n $pgid ]]; then docker rm --force --volumes "$pgid" >/dev/null; fi
  rm -f -- "$work"/{manual-db.sh,fixture.sh,lock,sample.dump,restored}
  rmdir "$work"
}
trap cleanup EXIT
pgid=$(docker run --pull=never --rm --detach --network=none -e POSTGRES_HOST_AUTH_METHOD=trust \
  -e POSTGRES_USER=vozzify -e POSTGRES_DB=vozzify postgres:17-alpine)
export work pgid
for attempt in {1..60}; do
  if docker exec "$pgid" pg_isready -h 127.0.0.1 -U vozzify >/dev/null; then break; fi
  sleep 1
done
sql() { docker exec "$pgid" psql -XAt -v ON_ERROR_STOP=1 -U vozzify -d "$1" -c "$2"; }
sql vozzify 'CREATE TABLE original(id int)'
docker exec "$pgid" createdb -U vozzify fixture
sql fixture 'CREATE TABLE users(id int); INSERT INTO users VALUES (1); CREATE TABLE tracks(id int)'
docker exec "$pgid" pg_dump -Fc -U vozzify fixture > "$work/sample.dump"
python3 -B manual.py restore "$work/sample.dump" --check-only | grep -F '1 users and 0 tracks'
cat > "$work/fixture.sh" <<'MOCK'
state=$work
systemctl() { return 0; }
compose() {
  [[ $1 == exec && $2 == -T && $3 == postgres ]] || return 1
  shift 3
  docker exec -i "$pgid" "$@"
}
MOCK
sed -e 's|^source /opt/vozzify/lib.sh$|source "$work/fixture.sh"|' \
    -e 's|/var/lib/vozzify-backup/lock|"$work/lock"|' manual-db.sh > "$work/manual-db.sh"
export suffix=1234567890abcdef1234567890abcdef
if operation=stage bash "$work/manual-db.sh" </dev/null; then exit 1; fi
[[ ! -f $work/restored ]]
if operation=swap bash "$work/manual-db.sh"; then exit 1; fi
[[ $(sql vozzify 'SELECT count(*) FROM original') == 0 ]]
[[ $(operation=stage bash "$work/manual-db.sh" < "$work/sample.dump") == $'1|0\nALTER DATABASE' ]]
[[ $(sql vozzify 'SELECT count(*) FROM original') == 0 ]]
operation=swap bash "$work/manual-db.sh"
[[ -f $work/restored ]]
[[ $(sql vozzify 'SELECT id FROM users') == 1 ]]
[[ $(sql postgres "SELECT datallowconn FROM pg_database WHERE datname='vozzify_previous_$suffix'") == f ]]
echo "PostgreSQL staged restore, transactional failure and rollback database verified"

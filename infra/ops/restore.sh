#!/usr/bin/env bash
source /opt/vozzify/lib.sh
initialize data
[[ ! -e "$state/restored" ]] || fail "Already restored"
pg() { compose exec -T postgres "$@"; }
query() { pg psql -XAt -U vozzify -d vozzify -v ON_ERROR_STOP=1 -c "$1" </dev/null; }
count=$(query "SELECT count(*) FROM pg_catalog.pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
 WHERE n.nspname NOT LIKE 'pg_%' AND n.nspname <> 'information_schema'
 AND c.relkind IN ('r','p','S','v','m','f')")
[[ $count == 0 ]] || fail "Database is not empty. No objects changed."
dump=$(mktemp /var/tmp/vozzify-restore.XXXXXXXX)
trap 'rm -f -- "$dump"' EXIT
cat > "$dump"
pg pg_restore --file=/dev/null --no-acl --no-owner < "$dump" || fail "Invalid PostgreSQL archive"
toc=$(pg pg_restore --list < "$dump")
for table in users tracks; do
  grep -q " TABLE public $table " <<<"$toc" || fail "Missing required table $table"
done
pg pg_restore --exit-on-error --single-transaction --no-acl --no-owner -U vozzify -d vozzify < "$dump"
query "SELECT 'Restored users: '||count(*) FROM public.users UNION ALL SELECT 'Restored tracks: '||count(*) FROM public.tracks"
touch "$state/restored"
bash backup/enable-backups.sh
echo "Restore complete. Hourly backups active. API and workers remain paused."

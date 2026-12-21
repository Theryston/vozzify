# Supplied over pinned SSH with a unique, operator-generated suffix. The
# controller holds the host lock from before staging until the new backup.
set -euo pipefail
source /opt/vozzify/lib.sh
role=data
[[ $suffix =~ ^[a-f0-9]{32}$ ]] || exit 1
candidate=vozzify_stage_$suffix
previous=vozzify_previous_$suffix
pg() { compose exec -T postgres "$@"; }
query() {
  pg psql -XAt -v ON_ERROR_STOP=1 -U vozzify -d "$1" -c "$2" </dev/null
}
discard() {
  pg dropdb --if-exists -U vozzify "$candidate" </dev/null
}
case "$operation" in
  stage)
    systemctl is-active --quiet vozzify-backup.timer
    pg createdb -U vozzify --template=template0 "$candidate" </dev/null
    trap discard EXIT
    pg pg_restore --exit-on-error --single-transaction --no-acl --no-owner -U vozzify -d "$candidate"
    query "$candidate" "SELECT (SELECT count(*) FROM public.users), (SELECT count(*) FROM public.tracks)"
    query postgres "ALTER DATABASE $candidate ALLOW_CONNECTIONS false"
    trap - EXIT
    ;;
  discard)
    discard
    ;;
  swap)
    # Avoid a timer connecting between the last backup and the rename.
    (
      exec 8>/var/lib/vozzify-backup/lock
      flock -w 60 8
      query postgres "BEGIN;
        ALTER DATABASE vozzify RENAME TO $previous;
        ALTER DATABASE $previous ALLOW_CONNECTIONS false;
        ALTER DATABASE $candidate RENAME TO vozzify;
        ALTER DATABASE vozzify ALLOW_CONNECTIONS true;
        COMMIT"
    )
    touch "$state/restored"
    systemctl start vozzify-backup.service
    systemctl is-active --quiet vozzify-backup.timer
    ;;
  *) exit 1 ;;
esac

"""Prove the private path and restore a small fixture outside the target DB."""
import subprocess
from cloud import connection, remote, settings


def main():
    if settings()["mode"] != "restore":
        raise SystemExit("Only run before cutover")
    with connection("data") as ssh:
        remote(ssh, r"""
          cd /opt/vozzify
          source ./lib.sh
          initialize data
          compose exec -T postgres sh -ec '
            db="fixture_$$_source"
            copy="fixture_$$_restored"
            export PGUSER=vozzify
            createdb "$db"
            cleanup() { dropdb --if-exists "$copy"; dropdb "$db"; }
            trap cleanup EXIT
            createdb "$copy"
            psql -Xq -v ON_ERROR_STOP=1 -d "$db" -c "create table fixture as select generate_series(1,1000) as n"
            pg_dump -Fc "$db" | pg_restore --single-transaction --exit-on-error --no-owner --no-acl -d "$copy"
            test "$(psql -XAt -d "$copy" -c "select sum(n) from fixture")" = 500500
            echo "Restored 1000 synthetic rows with correct checksum"
            psql -XAt -d vozzify -c "select count(*) from pg_tables where schemaname=\$\$public\$\$"
          '
        """, stdin=subprocess.DEVNULL)
    with connection("api") as ssh:
        remote(ssh, """
          cd /opt/vozzify
          source ./lib.sh
          initialize api
          PGPASSWORD=$(setting POSTGRES_PASSWORD)
          export PGPASSWORD
          docker run --rm -e PGPASSWORD postgres:17-alpine psql -XAt -v ON_ERROR_STOP=1 \
            -h "$(setting DATA_IP)" -U vozzify -d vozzify -c 'SELECT current_database(),current_user'
        """, stdin=subprocess.DEVNULL)


if __name__ == "__main__":
    main()

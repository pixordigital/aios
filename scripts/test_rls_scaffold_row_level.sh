#!/usr/bin/env bash
set -euo pipefail

CONTAINER=rls-test-row
PORT=55432

# fresh container each run
docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
docker run -d --name "$CONTAINER" -p "$PORT:5432" -e POSTGRES_PASSWORD=test postgres:15-alpine

for _ in $(seq 1 30); do
  if pg_isready -h 127.0.0.1 -p "$PORT" -U postgres >/dev/null 2>&1; then break; fi
  sleep 1
done

psql_cmd() {
  PGPASSWORD=test psql -h 127.0.0.1 -p "$PORT" -U "$1" -d postgres -tA -v ON_ERROR_STOP=1 "${@:2}"
}

psql_cmd postgres <<'SQL'
CREATE TABLE users (id text PRIMARY KEY, org_id text NOT NULL);
ALTER TABLE users ENABLE ROW LEVEL SECURITY;
ALTER TABLE users FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS "users_org_isolation" ON "users";
CREATE POLICY "users_org_isolation" ON "users"
USING (org_id::text = current_setting('app.current_org_id', true))
WITH CHECK (org_id::text = current_setting('app.current_org_id', true));
INSERT INTO users (id, org_id) VALUES ('u1', 'org-a'), ('u2', 'org-b');
CREATE ROLE rls_user LOGIN PASSWORD 'test';
GRANT SELECT ON users TO rls_user;
SQL

no_org=$(psql_cmd rls_user -c "SELECT count(*) FROM users;")
org_a=$(psql_cmd rls_user -c "SELECT set_config('app.current_org_id', 'org-a', true); SELECT count(*) FROM users;" | tail -n 1)
bogus=$(psql_cmd rls_user -c "SELECT set_config('app.current_org_id', 'org-z', true); SELECT count(*) FROM users;" | tail -n 1)

echo "no_org=$no_org org_a=$org_a bogus=$bogus"
if [ "$no_org" = "0" ] && [ "$org_a" = "1" ] && [ "$bogus" = "0" ]; then
  echo "PASS: RLS row-level filtering verified"
else
  echo "FAIL: expected 0/1/0, got $no_org/$org_a/$bogus"
  exit 1
fi

docker rm -f "$CONTAINER" >/dev/null 2>&1 || true

#!/usr/bin/env bash
# 주 DB 의 첫 초기화 때 한 번 돈다(공식 이미지가 빈 데이터 폴더를 initdb 한 직후, docker-entrypoint-initdb.d).
# 복제 계정 하나를 만든다. 복제본은 데이터를 주에서 통째로 받으므로 이 파일이 돌지 않고, 계정도 복제돼 온다.
# 슬롯은 여기서 만들지 않는다 — 복제본이 pg_basebackup -C -S stage3_app_<자리> 로 받으면서 만든다(entrypoint.sh).
set -euo pipefail

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v repl_user="${PG_REPLICATION_USER:-replicator}" \
  -v repl_password="$PG_REPLICATION_PASSWORD" <<'SQL'
CREATE ROLE :"repl_user" WITH REPLICATION LOGIN PASSWORD :'repl_password';
SQL
echo "[stage3-initdb] 복제 계정 ${PG_REPLICATION_USER:-replicator} 을 만들었다"

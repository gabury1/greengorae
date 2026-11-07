#!/usr/bin/env bash
# 로컬 도커에서 3단계 PG 주 · 복제본을 두 컨테이너로 띄워 본다 — Route 53 · EC2 는 빼고.
#
#   1. deploy/stage3/compose.app.yaml 의 postgres 를 그대로(진입점 · 설정 · 초기화 스크립트) 두 벌 띄운다.
#      다른 것은 네트워크 하나: EC2 의 호스트 네트워크 대신 고정 IP 브리지(10.231.0.0/24)를 쓴다.
#   2. 복제가 붙는지 본다(pg_stat_replication · 슬롯 · 주에 쓴 행이 복제본에 보이나).
#   3. 승격: 옛 주를 멈추고(0단계) pg_promote() → 새 주에 쓰기. 걸린 시간을 잰다.
#   3b. 두 주 막기: 옛 주를 옛 데이터 그대로 다시 켜면(.env 를 못 고친 경우 · 고친 경우) 진입점이 띄우지 않는다.
#   4. 되붙이기: 옛 주의 볼륨을 비우고 PG_ROLE=replica 로 다시 띄워 새 주를 따라오게 한다.
#   5. 다시 받기: 슬롯이 이미 있는 채로 한 번 더 받는다(entrypoint.sh 의 「있는 슬롯을 쓴다」 길).
#
#   bash scripts/stage3/local/pg-replication-test.sh          # 돌리고 치운다
#   KEEP=1 bash scripts/stage3/local/pg-replication-test.sh   # 끝나도 컨테이너를 남긴다
#
# 호스트 포트를 열지 않는다(컨테이너끼리만 닿는다).
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../../.." && pwd)
work=$(mktemp -d)
net=stage3-deploy-pgtest
subnet=10.231.0.0/24
ip1=10.231.0.11
ip2=10.231.0.12
pass_db=$(openssl rand -hex 16)
pass_repl=$(openssl rand -hex 16)

ms() { date +%s%3N; }
log() { echo "$(date '+%H:%M:%S.%3N') $*"; }

cleanup() {
  [ "${KEEP:-0}" = 1 ] && { log "KEEP=1 — 남긴다: $work"; return; }
  for p in 1 2; do docker compose -p "stage3-pgtest-$p" -f "$work/compose.app.yaml" -f "$work/override-$p.yaml" --env-file "$work/env-$p" down -v >/dev/null 2>&1 || true; done
  docker network rm "$net" >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT

# compose.app.yaml 과 postgres/ 를 작업 폴더로 복사한다 — ./postgres 바인드가 그 폴더 기준이다
cp "$root/deploy/stage3/compose.app.yaml" "$work/"
cp -a "$root/deploy/stage3/postgres" "$work/"
# 컨테이너 안 postgres 사용자가 읽을 수 있어야 한다(체크아웃이 umask 077 이면 0700 이다). bootstrap.sh 도 같은 일을 한다
chmod 0755 "$work"
chmod -R go+rX "$work/postgres"

docker network create --subnet "$subnet" "$net" >/dev/null

write_env() { # $1 자리 $2 역할 $3 주 호스트 $4 자기 IP
  cat >"$work/env-$1" <<EOF
TEMPIO_IMAGE_TAG=stage3-localtest
POSTGRES_PASSWORD=$pass_db
PG_ROLE=$2
PG_SLOT_NAME=stage3_app_$1
PG_PRIMARY_HOST=$3
PG_SELF_IP=$4
PG_REPLICATION_PASSWORD=$pass_repl
PG_REPLICATION_PEERS=$ip1 $ip2
PG_CLIENT_CIDR=$subnet
EOF
}
write_override() { # $1 자리 $2 IP
  cat >"$work/override-$1.yaml" <<EOF
services:
  postgres:
    container_name: stage3-pgtest-$1
    network_mode: !reset null
    networks:
      pgtest:
        ipv4_address: $2
networks:
  pgtest:
    name: $net
    external: true
EOF
}
up() { # $1 자리
  docker compose -p "stage3-pgtest-$1" -f "$work/compose.app.yaml" -f "$work/override-$1.yaml" --env-file "$work/env-$1" \
    up -d --wait --wait-timeout 300 postgres
}
psql_on() { # $1 자리 $2 SQL
  docker exec -i "stage3-pgtest-$1" psql -U tempio -d tempio -Atq -v ON_ERROR_STOP=1 -c "$2"
}

write_env 1 primary "$ip1" "$ip1"; write_override 1 "$ip1"
write_env 2 replica "$ip1" "$ip2"; write_override 2 "$ip2"

log "== 1. 주(1) 띄우기"
t=$(ms); up 1; log "주 healthy — $(( $(ms) - t ))ms"
psql_on 1 "SHOW max_connections" | sed 's/^/   max_connections=/'
psql_on 1 "SELECT rolname FROM pg_roles WHERE rolreplication AND rolname='replicator'" | sed 's/^/   복제 계정: /'
psql_on 1 "CREATE TABLE stage3_probe(id serial PRIMARY KEY, at timestamptz DEFAULT now(), note text); INSERT INTO stage3_probe(note) SELECT 'before-replica-' || g FROM generate_series(1,1000) g"

log "== 2. 복제본(2) 띄우기 — pg_basebackup -R"
t=$(ms); up 2; log "복제본 healthy — $(( $(ms) - t ))ms"
psql_on 2 "SELECT 'in_recovery=' || pg_is_in_recovery()"
psql_on 1 "SELECT 'replication: ' || client_addr || ' ' || state || ' ' || sync_state FROM pg_stat_replication"
psql_on 1 "SELECT 'slot: ' || slot_name || ' active=' || active || ' wal_status=' || wal_status FROM pg_replication_slots"
psql_on 1 "INSERT INTO stage3_probe(note) VALUES ('after-replica')"
t=$(ms)
until [ "$(psql_on 2 "SELECT count(*) FROM stage3_probe WHERE note='after-replica'")" = 1 ]; do sleep 0.05; done
log "주에 쓴 행이 복제본에 보이기까지 $(( $(ms) - t ))ms"
psql_on 2 "SELECT 'replica rows=' || count(*) FROM stage3_probe"
if psql_on 2 "INSERT INTO stage3_probe(note) VALUES ('must-fail')" 2>/dev/null; then
  echo "복제본에 쓰기가 됐다 — 틀렸다"; exit 1
fi
log "복제본 쓰기는 거부된다(읽기 전용) — 맞다"
psql_on 2 "SHOW max_connections" | sed 's/^/   복제본 max_connections=/'

log "== 3. 승격 — 0단계 옛 주 멈추기 → pg_promote()"
psql_on 1 "INSERT INTO stage3_probe(note) SELECT 'last-writes-' || g FROM generate_series(1,100) g"
t0=$(ms)
docker stop -t 60 stage3-pgtest-1 >/dev/null
t1=$(ms); log "0단계 옛 주 멈춤 — $((t1 - t0))ms"
psql_on 2 "SELECT 'before promote: receive=' || pg_last_wal_receive_lsn() || ' replay=' || pg_last_wal_replay_lsn() || ' last_xact=' || coalesce(pg_last_xact_replay_timestamp()::text,'-')"
[ "$(psql_on 2 "SELECT pg_promote(true, 60)")" = t ] || { echo "pg_promote 실패"; exit 1; }
t2=$(ms); log "1단계 pg_promote() — $((t2 - t1))ms"
[ "$(psql_on 2 "SELECT pg_is_in_recovery()")" = f ] || { echo "아직 복구 중"; exit 1; }
psql_on 2 "INSERT INTO stage3_probe(note) VALUES ('after-promote')"
t3=$(ms); log "새 주에 첫 쓰기 — $((t3 - t2))ms · 0단계부터 합 $((t3 - t0))ms"
psql_on 2 "SELECT 'rows on new primary: before-replica=' || count(*) FILTER (WHERE note LIKE 'before-replica-%') || ' last-writes=' || count(*) FILTER (WHERE note LIKE 'last-writes-%') || ' after-promote=' || count(*) FILTER (WHERE note='after-promote') FROM stage3_probe"

log "== 3b. 옛 주가 옛 데이터로 다시 켜진다 — 두 주 막기"
refused() { # 컨테이너가 「막음」을 남기고 멈춰 있나
  for _ in $(seq 1 50); do
    if docker logs stage3-pgtest-1 2>&1 | grep -q "막음:.*$1" &&
      { [ "$(docker inspect -f '{{.State.Running}}' stage3-pgtest-1)" != true ] ||
        [ "$(docker inspect -f '{{.RestartCount}}' stage3-pgtest-1)" -gt 0 ]; }; then return 0; fi
    sleep 0.2
  done
  return 1
}
# (가) .env 를 못 고친 채 켜졌다 — PG_ROLE=primary, 레코드는 새 주(ip2)로 갔다
write_env 1 primary "$ip2" "$ip1"
docker compose -p stage3-pgtest-1 -f "$work/compose.app.yaml" -f "$work/override-1.yaml" --env-file "$work/env-1" up -d postgres >/dev/null 2>&1
refused "$ip2 를 가리킨다" || { docker logs stage3-pgtest-1 2>&1 | tail -5; echo "레코드가 딴 곳인데 옛 주가 주로 떴다"; exit 1; }
log "(가) 레코드가 새 주를 가리키면 옛 주가 뜨지 않는다"
docker stop stage3-pgtest-1 >/dev/null
# (나) promote-replica.sh 가 .env 를 replica 로 고쳤다
write_env 1 replica "$ip2" "$ip1"
docker compose -p stage3-pgtest-1 -f "$work/compose.app.yaml" -f "$work/override-1.yaml" --env-file "$work/env-1" up -d --force-recreate postgres >/dev/null 2>&1
refused "이 기계는 복제본" || { docker logs stage3-pgtest-1 2>&1 | tail -5; echo "PG_ROLE=replica 인데 주 데이터로 떴다"; exit 1; }
log "(나) PG_ROLE=replica 면 주의 데이터로 뜨지 않는다"

log "== 4. 되붙이기 — 옛 주(1)를 비우고 새 주(2)의 복제본으로"
docker compose -p stage3-pgtest-1 -f "$work/compose.app.yaml" -f "$work/override-1.yaml" --env-file "$work/env-1" down -v >/dev/null
write_env 1 replica "$ip2" "$ip1"
t=$(ms); up 1; log "옛 주가 복제본으로 healthy — $(( $(ms) - t ))ms"
psql_on 1 "SELECT 'in_recovery=' || pg_is_in_recovery()"
psql_on 2 "SELECT 'replication: ' || client_addr || ' ' || state FROM pg_stat_replication"
psql_on 2 "SELECT 'slot: ' || slot_name || ' active=' || active FROM pg_replication_slots ORDER BY 1"
psql_on 2 "INSERT INTO stage3_probe(note) VALUES ('after-rejoin')"
t=$(ms)
until [ "$(psql_on 1 "SELECT count(*) FROM stage3_probe WHERE note='after-rejoin'")" = 1 ]; do sleep 0.05; done
log "새 주에 쓴 행이 되붙은 복제본에 보이기까지 $(( $(ms) - t ))ms"

log "== 5. 다시 받기 — 슬롯 stage3_app_1 이 새 주에 남아 있는 채로 1을 또 비우고 받는다(있는 슬롯을 쓰는 길)"
docker compose -p stage3-pgtest-1 -f "$work/compose.app.yaml" -f "$work/override-1.yaml" --env-file "$work/env-1" down -v >/dev/null
t=$(ms); up 1; log "다시 받은 복제본 healthy — $(( $(ms) - t ))ms"
docker logs stage3-pgtest-1 2>&1 | grep -q '이미 있다' || { echo "있는 슬롯을 쓰는 길을 안 탔다"; exit 1; }
psql_on 2 "SELECT 'slot: ' || slot_name || ' active=' || active FROM pg_replication_slots ORDER BY 1"
psql_on 2 "INSERT INTO stage3_probe(note) VALUES ('after-rebase')"
until [ "$(psql_on 1 "SELECT count(*) FROM stage3_probe WHERE note='after-rebase'")" = 1 ]; do sleep 0.05; done
log "다시 받은 복제본도 따라온다"

log "== 끝 — 전부 통과"

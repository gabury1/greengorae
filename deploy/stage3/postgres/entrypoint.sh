#!/usr/bin/env bash
# 3단계 postgres 진입점 — 공식 이미지의 docker-entrypoint.sh 앞에서 두 가지를 하고 넘긴다.
#
#   1. pg_hba.conf 를 환경 변수로 만든다(/etc/postgresql/stage3/pg_hba.conf, compose 의 -c hba_file).
#      복제 연결은 앱 EC2 두 대의 사설 IP(/32)만, 일반 연결은 VPC 대역에서 tempio 계정만 받는다.
#      두 대가 같은 내용을 갖는다 — 승격 뒤 옛 주가 복제본으로 다시 붙을 때 고칠 것이 없게.
#   2. PG_ROLE=replica 이고 데이터 폴더가 비었으면 주(PG_PRIMARY_HOST)에서 pg_basebackup -R 로 받는다.
#      슬롯은 받을 때 -C 로 주에 만든다(PG_SLOT_NAME). 슬롯이 이미 있으면(다시 받기) 있는 슬롯을 쓴다.
#   3. 옛 주가 주로 다시 뜨는 것을 막는다(두 주). 데이터가 주의 것(standby.signal 없음)인데
#        - PG_ROLE=replica 이거나(승격 뒤 promote-replica.sh 가 옛 주의 .env 를 replica 로 고친다)
#        - db.stage3.internal 이 자기(PG_SELF_IP)가 아닌 곳을 가리키면(승격 뒤 레코드가 새 주로 갔다)
#      띄우지 않고 끝난다. 옛 주 EC2 가 꺼져 있어 .env 를 못 고친 채 다시 켜져도 두 번째 조건이 막는다.
#      이름이 안 풀리면 막지 않는다(DNS 가 잠깐 안 될 때 주가 못 뜨는 쪽이 더 나쁘다).
#
# 그 밖에 데이터 폴더가 이미 있으면 데이터가 정한다(standby.signal 이 있으면 복제본).
# 승격된 복제본은 standby.signal 이 지워져 있어 다시 켜도 주로 뜬다.
#
# 환경 변수(compose.app.yaml): PG_ROLE · PG_PRIMARY_HOST · PG_SELF_IP · PG_SLOT_NAME · PG_REPLICATION_USER ·
#   PG_REPLICATION_PASSWORD · PG_REPLICATION_PEERS · PG_CLIENT_CIDR · POSTGRES_USER · POSTGRES_DB
set -euo pipefail

log() { echo "$(date '+%Y-%m-%dT%H:%M:%S%z') [stage3-entrypoint] $*" >&2; }

: "${PGDATA:=/var/lib/postgresql/data}"
: "${PG_ROLE:?}"
: "${PG_REPLICATION_USER:=replicator}"
: "${PG_REPLICATION_PASSWORD:?}"
: "${PG_REPLICATION_PEERS:?}"
: "${PG_CLIENT_CIDR:?}"
: "${POSTGRES_USER:=tempio}"
: "${POSTGRES_DB:=tempio}"

case "$PG_ROLE" in
  primary | replica) ;;
  *) log "PG_ROLE 은 primary 나 replica 여야 한다: $PG_ROLE"; exit 1 ;;
esac

# ── 1. pg_hba.conf ────────────────────────────────────────────
hba_dir=/etc/postgresql/stage3
install -d -m 0755 "$hba_dir"
{
  echo "# stage3 entrypoint.sh 가 기동 때마다 만든다. 고치려면 .env 의 PG_REPLICATION_PEERS · PG_CLIENT_CIDR 를 고친다."
  echo "# TYPE  DATABASE     USER                 ADDRESS             METHOD"
  # 컨테이너 안 유닉스 소켓(docker exec psql) — 바깥에서는 닿지 않는다. 공식 이미지 초기화도 이 길을 쓴다.
  echo "local   all          all                                      trust"
  echo "host    all          all                  127.0.0.1/32        scram-sha-256"
  for ip in $PG_REPLICATION_PEERS; do
    echo "host    replication  $PG_REPLICATION_USER $ip/32 scram-sha-256"
  done
  echo "host    $POSTGRES_DB  $POSTGRES_USER  $PG_CLIENT_CIDR  scram-sha-256"
} >"$hba_dir/pg_hba.conf"
chmod 0644 "$hba_dir/pg_hba.conf"
log "pg_hba.conf 생성 — 복제: $PG_REPLICATION_PEERS · 앱: $PG_CLIENT_CIDR"

# ── 2. 복제본 첫 기동 ─────────────────────────────────────────
if [ "$PG_ROLE" = replica ] && [ ! -s "$PGDATA/PG_VERSION" ]; then
  : "${PG_PRIMARY_HOST:?}"
  : "${PG_SLOT_NAME:?}"
  log "복제본 — 데이터 폴더가 비었다. 주 $PG_PRIMARY_HOST 를 기다린다"
  until pg_isready -q -h "$PG_PRIMARY_HOST" -p 5432 -t 3; do sleep 2; done

  install -d -o postgres -g postgres -m 0700 "$PGDATA"
  export PGPASSWORD="$PG_REPLICATION_PASSWORD"
  started=$(date +%s)
  basebackup() {
    # -R: standby.signal 과 primary_conninfo(+ primary_slot_name)를 postgresql.auto.conf 에 쓴다.
    # -X stream: 받는 동안 생긴 WAL 을 같이 받는다. -c fast: 주에서 바로 체크포인트를 친다.
    gosu postgres pg_basebackup -h "$PG_PRIMARY_HOST" -p 5432 -U "$PG_REPLICATION_USER" \
      -D "$PGDATA" -R -X stream -c fast -S "$PG_SLOT_NAME" "$@"
  }
  if ! basebackup -C 2>/tmp/basebackup.err; then
    cat /tmp/basebackup.err >&2
    if grep -q 'already exists' /tmp/basebackup.err; then
      log "슬롯 $PG_SLOT_NAME 이 주에 이미 있다 — 그 슬롯으로 다시 받는다"
      basebackup
    else
      exit 1
    fi
  fi
  unset PGPASSWORD
  log "pg_basebackup 끝 — $(($(date +%s) - started))초. 복제본으로 띄운다"
fi

# ── 3. 옛 주 막기 ──────────────────────────────────────────────
if [ -s "$PGDATA/PG_VERSION" ] && [ ! -f "$PGDATA/standby.signal" ]; then
  if [ "$PG_ROLE" = replica ]; then
    log "막음: 이 기계는 복제본(PG_ROLE=replica)인데 데이터는 주의 것이다 — 승격 뒤의 옛 주다."
    log "      복제본으로 다시 붙이려면 볼륨을 비우고 다시 띄운다(deploy/stage3/README.md 「옛 주 되붙이기」)."
    exit 1
  fi
  if [ -n "${PG_SELF_IP:-}" ] && [ -n "${PG_PRIMARY_HOST:-}" ]; then
    resolved=$(getent hosts "$PG_PRIMARY_HOST" | awk 'NR==1{print $1}' || true)
    if [ -n "$resolved" ] && [ "$resolved" != "$PG_SELF_IP" ]; then
      log "막음: $PG_PRIMARY_HOST 가 $resolved 를 가리킨다(이 기계는 $PG_SELF_IP) — 다른 기계가 주다."
      log "      이 데이터로 주를 띄우면 주가 둘이 된다. 볼륨을 비우고 PG_ROLE=replica 로 다시 띄운다."
      exit 1
    fi
  fi
fi

exec docker-entrypoint.sh "$@"

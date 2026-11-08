#!/usr/bin/env bash
# 3단계 DB 승격 — DB EC2 2번(stage3-db-2)의 복제본을 주로 올린다(1번의 주 DB 가 죽었을 때). 파이에서 사람이 돌린다.
#
#   promote-replica.sh [--old-primary-fenced] [--skip-app-check] [--yes]
#     --old-primary-fenced  0단계를 건너뛴다 — 옛 주(1번)를 이미 멈췄을 때(아래 0단계가 안내한 명령을 친 뒤)
#     --skip-app-check      3단계(앱 · 저장 모듈이 새 주에 붙었나)를 건너뛴다
#     --yes                 묻지 않는다
#
#   0. 옛 주를 먼저 막는다. SSH 로 닿으면 그 postgres 를 멈추고 .env 를 PG_ROLE=replica 로 고친다
#      (다시 켜져도 진입점이 주로 띄우지 않는다). 안 닿으면 그 EC2 를 멈추는 명령을 보이고 끝난다 —
#      멈춘 뒤 --old-primary-fenced 로 다시 부른다. 막지 않고 올리면 주가 둘이 된다.
#   1. 2번에서 pg_promote() — 올리기 전 복제본이 받은 · 되감은 WAL 위치와 마지막 트랜잭션 시각을 남긴다.
#   2. db.stage3.internal 을 2번 사설 IP 로 바꾼다(Route 53 UPSERT, TTL 10) → INSYNC 까지 기다린다.
#      2번 .env 를 PG_ROLE=primary 로 고친다.
#   3. 앱 · 저장 모듈이 다시 붙나 — 새 주의 pg_stat_activity 에 앱 · 수집 EC2 에서 온 연결이 보이는지,
#      각 앱 EC2 안에서 앱 헬스가 통과하는지 본다(TTL 10초 + 연결 풀의 다시 붙기).
#   단계마다 「STEP … ms=」를 남기고, 끝에 합을 낸다(1번 죽이기 시험의 「승격까지 시간」).
#
# ⚠️ db.stage3.internal 은 테라폼(aws_route53_record.stage3_db)도 쥐고 있다. 승격 뒤 그대로 apply 하면
#    레코드가 1번으로 되돌아간다. 출력 끝의 경고대로 테라폼을 먼저 고친다.
# 필요한 것: aws CLI(Route 53 — 파이 자격 증명. 개발 배포 역할에는 없다), jq, ssh, 테라폼 출력값.
set -euo pipefail
# shellcheck source=scripts/stage3/lib.sh
. "$(dirname "$0")/lib.sh"

APP_CHECK_TIMEOUT=${APP_CHECK_TIMEOUT:-120}
DB_RECORD=${DB_RECORD:-db.stage3.internal}
OLD=1
NEW=2

usage() {
  sed -n '3,7p' "$0" >&2
  exit 2
}
FENCED=0
SKIP_APP_CHECK=0
YES=0
while [ $# -gt 0 ]; do
  case "$1" in
    --old-primary-fenced) FENCED=1 ;;
    --skip-app-check) SKIP_APP_CHECK=1 ;;
    --yes) YES=1 ;;
    *) usage ;;
  esac
  shift
done

start_run_log promote-replica
check_ssh_key
load_outputs
old_ip=$(db_public_ip $OLD)
old_iid=$(db_instance_id $OLD)
new_ip=$(db_public_ip $NEW)
new_priv=$(db_private_ip $NEW)
zone=$(out .private_zone_id)

# psql_on <공인 IP> <SQL> — 컨테이너 안 유닉스 소켓으로(비밀번호 없이). 한 줄 결과
psql_on() {
  rsh "$1" "docker exec -i tempio-postgres psql -U tempio -d tempio -Atq -v ON_ERROR_STOP=1 -c $(printf '%q' "$2")"
}
set_pg_role() { # $1 공인 IP $2 역할
  rsh "$1" "cd $STAGE3_REMOTE_DIR && sed -i 's/^PG_ROLE=.*/PG_ROLE=$2/' .env && grep -q '^PG_ROLE=$2\$' .env"
}

log "승격: db-$NEW($new_ip · 사설 $new_priv)의 복제본을 주로 올린다. 옛 주 db-$OLD($old_iid · $old_ip)"
if [ "$YES" = 0 ]; then
  read -r -p "계속하나? 되돌리려면 옛 주를 비우고 다시 받아야 한다 [yes/아니오] " answer
  [ "$answer" = yes ] || die "그만둔다"
fi

T0=$(now_ms)

# ── 0. 옛 주 막기 ────────────────────────────────────────────
if [ "$FENCED" = 1 ]; then
  log "0단계 건너뜀(--old-primary-fenced) — 옛 주는 이미 멈췄다고 믿는다"
else
  step_begin fence "db-$OLD 의 postgres 를 멈춘다"
  old_lsn=""
  if STAGE3_SSH_CONNECT_TIMEOUT=8 rsh "$old_ip" true 2>/dev/null; then
    # 멈추기 직전 옛 주의 WAL 위치 — 복제본이 어디까지 받았는지와 대 본다(잃은 쓰기 가늠)
    old_lsn=$(psql_on "$old_ip" "SELECT pg_current_wal_lsn()" 2>/dev/null || true)
    if rsh "$old_ip" "docker stop -t 60 tempio-postgres >/dev/null; [ \"\$(docker inspect -f '{{.State.Running}}' tempio-postgres)\" = false ]"; then
      set_pg_role "$old_ip" replica || log "옛 주 .env 를 못 고쳤다 — 진입점의 레코드 확인이 대신 막는다"
      step_end ok "옛 주 postgres 멈춤 · .env PG_ROLE=replica · 멈추기 직전 LSN=${old_lsn:-?}"
    else
      step_end fail
      die "옛 주 postgres 를 못 멈췄다 — 아무것도 올리지 않았다"
    fi
  else
    step_end fail "SSH 로 닿지 않는다"
    cat <<EOF

  옛 주 db-$OLD 에 닿지 않는다. 그 EC2 를 먼저 멈춘다(펜싱):

    aws ec2 stop-instances --instance-ids $old_iid --force
    aws ec2 wait instance-stopped --instance-ids $old_iid

  멈춘 뒤 다시 부른다:

    $0 --old-primary-fenced

  (멈춘 EC2 를 나중에 켜도 db.stage3.internal 이 새 주를 가리키면 진입점이 옛 데이터로 주를 띄우지 않는다.)
EOF
    exit 2
  fi
fi

# ── 1. pg_promote() ──────────────────────────────────────────
step_begin promote "db-$NEW"
state=$(psql_on "$new_ip" "SELECT pg_is_in_recovery()") || die "db-$NEW postgres 에 못 붙었다"
[ "$state" = t ] || die "db-$NEW 이 복제본이 아니다(pg_is_in_recovery=$state) — 이미 올렸나?"
before=$(psql_on "$new_ip" "SELECT 'receive=' || coalesce(pg_last_wal_receive_lsn()::text,'-') || ' replay=' || coalesce(pg_last_wal_replay_lsn()::text,'-') || ' last_xact=' || coalesce(pg_last_xact_replay_timestamp()::text,'-')")
log "올리기 전 복제본: $before"
if [ -n "${old_lsn:-}" ]; then
  gap=$(psql_on "$new_ip" "SELECT pg_wal_lsn_diff('$old_lsn', coalesce(pg_last_wal_receive_lsn(), '0/0'))" || echo "?")
  log "옛 주 멈추기 직전 LSN 과의 차이 ${gap}바이트(0 이하면 그때까지 쓴 것은 다 받았다. 멈추는 동안의 쓰기는 정상 종료가 보낸다)"
fi
[ "$(psql_on "$new_ip" "SELECT pg_promote(true, 60)")" = t ] || { step_end fail; die "pg_promote 가 60초 안에 끝나지 않았다"; }
[ "$(psql_on "$new_ip" "SELECT pg_is_in_recovery()")" = f ] || { step_end fail; die "올린 뒤에도 복구 중이다"; }
psql_on "$new_ip" "SELECT txid_current()" >/dev/null || { step_end fail; die "새 주에 쓰기가 안 된다"; }
step_end ok "db-$NEW 이 주다(쓰기 확인)"

# ── 2. db.stage3.internal ────────────────────────────────────
step_begin dns "$DB_RECORD → $new_priv"
change=$(printf '{"Comment":"stage3 promote-replica","Changes":[{"Action":"UPSERT","ResourceRecordSet":{"Name":"%s","Type":"A","TTL":10,"ResourceRecords":[{"Value":"%s"}]}}]}' "$DB_RECORD" "$new_priv")
change_id=$(aws route53 change-resource-record-sets --hosted-zone-id "$zone" --change-batch "$change" \
  --query 'ChangeInfo.Id' --output text) || { step_end fail; die "레코드를 못 바꿨다 — 새 주는 올라갔다. 손으로 $DB_RECORD 를 $new_priv 로 바꾼다"; }
aws route53 wait resource-record-sets-changed --id "$change_id"
step_end ok "$change_id INSYNC"
set_pg_role "$new_ip" primary || log "db-$NEW .env 를 PG_ROLE=primary 로 못 고쳤다 — 손으로 고친다"

# ── 3. 앱 · 저장 모듈이 다시 붙나 ─────────────────────────────
if [ "$SKIP_APP_CHECK" = 0 ]; then
  step_begin reconnect "새 주에 앱 · 수집 EC2 에서 온 연결 · 각 앱 EC2 헬스(최대 ${APP_CHECK_TIMEOUT}초)"
  peers=$(printf "'%s','%s','%s','%s'" "$(app_private_ip 1)" "$(app_private_ip 2)" "$(ingest_private_ip 1)" "$(ingest_private_ip 2)")
  deadline=$(($(date +%s) + APP_CHECK_TIMEOUT))
  conns=""
  while [ "$(date +%s)" -lt "$deadline" ]; do
    conns=$(psql_on "$new_ip" "SELECT string_agg(host(client_addr) || '=' || n, ' ') FROM (SELECT client_addr, count(*) n FROM pg_stat_activity WHERE usename='tempio' AND host(client_addr) IN ($peers) GROUP BY 1) t" || true)
    [ -n "$conns" ] && break
    sleep 2
  done
  health=""
  for n in 1 2; do
    ip=$(app_public_ip "$n")
    if STAGE3_SSH_CONNECT_TIMEOUT=5 rsh "$ip" "curl -fsS -o /dev/null -m 3 http://127.0.0.1:8000$STAGE3_HEALTH_PATH" 2>/dev/null; then
      health+="app-$n=ok "
    else
      health+="app-$n=fail "
    fi
  done
  if [ -n "$conns" ]; then
    step_end ok "연결 $conns · 헬스 $health"
  else
    # 앱 연결 풀은 요청이 와야 연결을 만든다 — 요청이 없으면 0 이 정상일 수 있다
    step_end fail "앱 · 수집 EC2 에서 온 연결이 아직 없다(요청이 없으면 그럴 수 있다) · 헬스 $health"
  fi
else
  log "3단계 건너뜀(--skip-app-check)"
fi

log "PROMOTE_OK 새 주 db-$NEW($new_priv) · 0단계부터 합 $(($(now_ms) - T0))ms"
cat <<EOF

⚠️ 테라폼이 $DB_RECORD 를 아직 db-1 로 쥐고 있다(envs/dev/stage3-network.tf, aws_route53_record.stage3_db).
   이대로 terraform apply 하면 레코드가 옛 주(db-1)로 되돌아간다 — 앱 · 수집 · 람다가 멈춘 옛 주로 가고,
   새 주(db-2)를 다시 켜면 진입점이 「레코드가 다른 곳을 가리킨다」며 띄우지 않는다.
   apply 전에 records 를 aws_instance.stage3_db["2"].private_ip 로 고치거나, 옛 주를 되붙이고 되돌린 뒤 apply 한다.
   plg 의 postgres exporter 대상(deploy/stage3/plg/prometheus.yml 의 stage3-db-1)도 stage3-db-2 로 바꾼다.

다음: 옛 주를 복제본으로 되붙이기 — deploy/stage3/README.md 「옛 주 되붙이기」
EOF

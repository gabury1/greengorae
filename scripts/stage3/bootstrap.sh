#!/usr/bin/env bash
# 3단계 개발 환경 처음 띄우기 — 테라폼 apply 뒤 한 번. 파이에서 돈다. 다시 돌려도 된다(있는 것은 그대로 둔다).
#
#   bootstrap.sh <이미지 태그> [--from 단계 | --only 단계]
#     <이미지 태그>  ECR stage3-tempio 의 태그(stage3-<커밋 짧은 해시>) — 앱 · 수집 EC2 .env 의 TEMPIO_IMAGE_TAG 가 된다
#     단계: ready files pg-primary pg-replica migrate brokers apps failover check
#
# 역할은 셋이다(EC2 두 대씩): 앱(server) · DB(postgres · postgres exporter) · 수집(수신 · 저장). node exporter 는 모두.
#
#   ready       여덟 대(앱 · DB · 수집 · 브로커)의 cloud-init(Docker · awscli)이 끝났나 기다린다
#   files       앱 · 수집 EC2: compose.app.yaml 을 올리고 .env 를 만든다(0600)
#               DB EC2: compose.db.yaml · postgres/ · postgres-exporter/(사설 IP 를 채운 queries.yaml) · .env(0600)
#               브로커 EC2: compose(EMQX) · cert-sync.sh · failover.sh · systemd 단위 · /etc/stage3/broker.env
#   pg-primary  DB 1번 postgres(주) — 첫 초기화 때 복제 계정을 만든다. 그 뒤 node · postgres exporter
#   pg-replica  DB 2번 postgres(복제본) — pg_basebackup -R 로 받는다. 1번에 streaming 이 보일 때까지. 그 뒤 exporter 둘
#   migrate     DB 1번에서 새 이미지의 일회성 컨테이너(compose.db.yaml 의 migrate)로 스키마를 올린다
#   brokers     탄력적 IP 를 쥔 쪽 먼저: 인증서 받기(Let's Encrypt) → 브로커(EMQX). 다른 쪽: S3 에서 내려받기 → 브로커
#   apps        앱 EC2 두 대: 앱(server)만 → 그 EC2 안 헬스 → ALB target-in-service. 예전 배치의 수신 · 저장이 남아 있으면
#               지운다(수집 EC2 의 수신과 겹치지 않게 수집보다 먼저). 그다음 수집 EC2 두 대: 수신 · 저장
#   failover    두 브로커에 넘김 서비스를 켠다(탄력적 IP 를 쥔 쪽은 지켜보기만)
#   check       복제 · 대상 그룹 · 사설 레코드 · 수집 컨테이너 · 공개 WSS · 공개 API 를 한 번에 본다
#
# .env 의 비밀값은 이미 있으면 거기서 읽어 같게 쓰고, 없으면 여기서 난수로 만든다 — API 키 · JWT · 초대 코드는 앱 1번 .env
# (앱 · 수집 네 대가 같은 값), 복제 비밀번호는 DB 1번 .env(DB 두 대가 같은 값). 파이에는 남기지 않는다.
# DB 비밀번호는 테라폼 출력값 stage3_db_password.
# 값은 scripts/stage3/lib.sh 머리말, 더해서:
#   STAGE3_DB_PASSWORD   테라폼 대신 줄 DB 비밀번호(STAGE3_OUTPUTS_FILE 을 쓸 때)
#   STAGE3_VPC_CIDR      pg_hba 앱 대역(기본: 기본 VPC 의 CIDR 을 aws 로 읽는다)
#   STAGE3_ACME_EMAIL    Let's Encrypt 등록 메일(기본 없음)
#   STAGE3_ACME_SERVER   ACME 디렉터리(기본 운영 — 스테이징은 허브가 못 믿는다)
#   STAGE3_LOKI_URL      앱 · 수집 EC2(와 스키마 올리기)의 Loki push 주소(기본: 운영 plg. 표지 env=stage3 로 운영 로그와 나뉜다)
set -euo pipefail
# shellcheck source=scripts/stage3/lib.sh
. "$(dirname "$0")/lib.sh"

STEPS=(ready files pg-primary pg-replica migrate brokers apps failover check)
usage() {
  sed -n '3,6p' "$0" >&2
  exit 2
}
TAG=""
FROM=""
ONLY=""
while [ $# -gt 0 ]; do
  case "$1" in
    --from) FROM=${2:-}; shift ;;
    --only) ONLY=${2:-}; shift ;;
    -h | --help) usage ;;
    -*) usage ;;
    *)
      [ -z "$TAG" ] || usage
      TAG=$1
      ;;
  esac
  shift
done
[ -n "$TAG" ] || usage
for s in "$FROM" "$ONLY"; do
  [ -z "$s" ] || [[ " ${STEPS[*]} " == *" $s "* ]] || die "모르는 단계: $s (${STEPS[*]})"
done

start_run_log bootstrap
check_ssh_key
load_outputs
DEPLOY=$STAGE3_REPO_ROOT/deploy/stage3
REMOTE=$STAGE3_REMOTE_DIR

want() { # $1 단계 — 이번에 돌리나
  if [ -n "$ONLY" ]; then [ "$ONLY" = "$1" ]; return; fi
  if [ -n "$FROM" ]; then
    local s seen=0
    for s in "${STEPS[@]}"; do
      [ "$s" = "$FROM" ] && seen=1
      [ "$s" = "$1" ] && { [ "$seen" = 1 ]; return; }
    done
  fi
  return 0
}

psql_on() { # $1 공인 IP $2 SQL
  rsh "$1" "docker exec -i tempio-postgres psql -U tempio -d tempio -Atq -v ON_ERROR_STOP=1 -c $(printf '%q' "$2")"
}

app1=$(app_public_ip 1)
app2=$(app_public_ip 2)
db1=$(db_public_ip 1)
db2=$(db_public_ip 2)
ingest1=$(ingest_public_ip 1)
ingest2=$(ingest_public_ip 2)
broker1=$(broker_public_ip 1)
broker2=$(broker_public_ip 2)
log "태그 $TAG · 앱 $app1 $app2 · DB $db1 $db2 · 수집 $ingest1 $ingest2 · 브로커 $broker1 $broker2"

# ── ready ────────────────────────────────────────────────────
if want ready; then
  for host in "$app1" "$app2" "$db1" "$db2" "$ingest1" "$ingest2" "$broker1" "$broker2"; do
    step_begin "ready.$host" "cloud-init 끝(/home/ubuntu/USERDATA_DONE) · docker"
    ok=""
    for _ in $(seq 1 60); do
      if STAGE3_SSH_CONNECT_TIMEOUT=5 rsh "$host" "test -f /home/ubuntu/USERDATA_DONE && docker info >/dev/null" 2>/dev/null; then
        ok=1
        break
      fi
      sleep 10
    done
    [ -n "$ok" ] || { step_end fail; die "$host 가 10분 안에 준비되지 않았다(cloud-init 로그: /var/log/cloud-init-output.log)"; }
    step_end ok
  done
fi

# ── files ────────────────────────────────────────────────────
q() { out ".queue_urls[\"$1\"]"; } # 큐 이름 → URL
# 앱 · 수집 EC2 의 .env. 수집 n번만 수신 클라이언트 ID 가 greengorae-rx-n 이다 — 앱 EC2 는 수신을 띄우지 않지만,
# 손으로 띄워도 수집 쪽 영구 세션을 뺏지 않게 다른 이름(greengorae-rx-app-n)을 준다
render_service_env() { # $1 역할(app|ingest) $2 자리
  local role=$1 n=$2 client_id
  client_id=greengorae-rx-$n
  [ "$role" = app ] && client_id=greengorae-rx-app-$n
  cat <<EOF
# scripts/stage3/bootstrap.sh 가 만들었다($(date '+%Y-%m-%d %H:%M %z')) — $role-$n. 모양은 deploy/stage3/app.env.example
TEMPIO_IMAGE_TAG=$TAG
AWS_ACCOUNT_ID=${AWS_ACCOUNT_ID:-}
TEMPIO_ENVIRONMENT=dev
TEMPIO_APP_ENV=stage3
TEMPIO_DATABASE_URL=postgresql+psycopg://tempio:$DB_PASSWORD@$(out .db_host):5432/tempio
TEMPIO_MQTT_BROKER_HOST=$(out .mqtt_private_host)
TEMPIO_MQTT_BROKER_PORT=1883
TEMPIO_RECEIVER_CLIENT_ID=$client_id
TEMPIO_RECEIVER_SHARE_GROUP=greengorae-rx
TEMPIO_EMBEDDED_TICK_SCHEDULER=false
TEMPIO_APP_JOB_QUEUE=sqs
TEMPIO_APP_MQTT_ENABLED=false
TEMPIO_MIGRATE_ON_START=false
TEMPIO_CACHE_URL=$(out .cache_url)
TEMPIO_AWS_REGION=$AWS_REGION
TEMPIO_SQS_ENDPOINT_URL=
TEMPIO_REPORT_QUEUE_URL=$(q stage3-report)
TEMPIO_MANUAL_COMMAND_QUEUE_URL=$(q stage3-manual)
TEMPIO_AUTO_COMMAND_QUEUE_URL=$(q stage3-auto)
TEMPIO_SCHEDULE_TRIGGER_QUEUE_URL=$(q stage3-schedule-trigger)
TEMPIO_SCHEDULE_BUCKET_QUEUE_URL=$(q stage3-schedule-bucket)
TEMPIO_WATCHDOG_CHECK_QUEUE_URL=$(q stage3-watchdog-check)
TEMPIO_API_KEY=$API_KEY
TEMPIO_JWT_SECRET_KEY=$JWT_SECRET
TEMPIO_INVITE_CODE_HASH_SECRET=$INVITE_SECRET
TEMPIO_ENABLE_DEV_AUTH_TOKEN=false
TEMPIO_ENABLE_DEV_DASHBOARD_AUTH=true
TEMPIO_DEVICE_OFFLINE_THRESHOLD_SECONDS=90
TEMPIO_ZONE_SCHEDULE_TICK_SECONDS=300
TEMPIO_LOKI_URL=${STAGE3_LOKI_URL:-http://<LOKI_PRIVATE_IP>:3100/loki/api/v1/push}
STAGE3_HEALTH_PATH=$STAGE3_HEALTH_PATH
EOF
}

render_db_env() { # $1 자리
  local n=$1 role=primary
  [ "$n" = 2 ] && role=replica
  cat <<EOF
# scripts/stage3/bootstrap.sh 가 만들었다($(date '+%Y-%m-%d %H:%M %z')) — db-$n. 모양은 deploy/stage3/db-$n.env.example
POSTGRES_PASSWORD=$DB_PASSWORD
PG_ROLE=$role
PG_SLOT_NAME=stage3_db_$n
PG_PRIMARY_HOST=$(out .db_host)
PG_SELF_IP=$(db_private_ip "$n")
PG_REPLICATION_PASSWORD=$REPL_PASSWORD
PG_REPLICATION_PEERS=$(db_private_ip 1) $(db_private_ip 2)
PG_CLIENT_CIDR=$VPC_CIDR
TEMPIO_LOKI_URL=${STAGE3_LOKI_URL:-http://<LOKI_PRIVATE_IP>:3100/loki/api/v1/push}
EOF
}

# postgres exporter 질의의 자리표(@APP1_IP@ …)를 앱 · 수집 EC2 의 사설 IP 로 채운다
render_queries() {
  sed -e "s/@APP1_IP@/$(app_private_ip 1)/g" -e "s/@APP2_IP@/$(app_private_ip 2)/g" \
    -e "s/@INGEST1_IP@/$(ingest_private_ip 1)/g" -e "s/@INGEST2_IP@/$(ingest_private_ip 2)/g" \
    "$DEPLOY/postgres-exporter/queries.yaml"
}

render_broker_env() { # $1 자리
  local k=$1
  cat <<EOF
SELF_SLOT=$k
SELF_INSTANCE_ID=$(out ".brokers[\"$k\"].instance_id")
SELF_PRIVATE_IP=$(out ".brokers[\"$k\"].private_ip")
PEER_INSTANCE_ID=$(out ".brokers[\"$k\"].peer_instance_id")
PEER_PRIVATE_IP=$(out ".brokers[\"$k\"].peer_private_ip")
ELASTIC_IP_ALLOCATION_ID=$(out .elastic_ip_allocation_id)
PRIVATE_ZONE_ID=$(out .private_zone_id)
MQTT_PRIVATE_HOST=$(out .mqtt_private_host)
MQTT_PUBLIC_HOST=$(out .mqtt_host)
BROKER_TLS_BUCKET=$(out .broker_tls_bucket)
AWS_REGION=$AWS_REGION
ACME_EMAIL=${STAGE3_ACME_EMAIL:-}
ACME_SERVER=${STAGE3_ACME_SERVER:-https://acme-v02.api.letsencrypt.org/directory}
EOF
}

# 원격 파일을 바꿀 때만 바꾼다. 다르면 옛것을 .bak-<시각> 으로 남긴다. 표준 입력이 새 내용
remote_put() { # $1 주소 $2 원격 경로 $3 모드 $4 sudo(1) 여부
  local sudo=""
  [ "${4:-0}" = 1 ] && sudo="sudo -n"
  rsh "$1" "f=$2; t=\$(mktemp); cat >\"\$t\"
    if $sudo cmp -s \"\$t\" \"\$f\"; then echo \"SAME \$f\"; rm -f \"\$t\"; exit 0; fi
    if $sudo test -f \"\$f\"; then $sudo cp -p \"\$f\" \"\$f.bak-\$(date +%Y%m%d-%H%M%S)\"; fi
    $sudo install -m $3 \"\$t\" \"\$f\"; rm -f \"\$t\"; echo \"WROTE \$f\""
}

if want files; then
  step_begin files.secrets "앱 1번 · DB 1번 .env 에서 읽거나 새로 만든다"
  if [ -n "${STAGE3_DB_PASSWORD:-}" ]; then
    DB_PASSWORD=$STAGE3_DB_PASSWORD
  else
    DB_PASSWORD=$(terraform -chdir="$STAGE3_TF_DIR" output -raw stage3_db_password) || die "stage3_db_password 를 못 읽었다"
  fi
  existing_app=$(rsh "$app1" "cat $REMOTE/.env 2>/dev/null || true")
  existing_db=$(rsh "$db1" "cat $REMOTE/.env 2>/dev/null || true")
  pick() { sed -n "s/^$2=//p" <<<"$1" | head -1; } # $1 .env 내용 $2 키
  API_KEY=$(pick "$existing_app" TEMPIO_API_KEY)
  JWT_SECRET=$(pick "$existing_app" TEMPIO_JWT_SECRET_KEY)
  INVITE_SECRET=$(pick "$existing_app" TEMPIO_INVITE_CODE_HASH_SECRET)
  REPL_PASSWORD=$(pick "$existing_db" PG_REPLICATION_PASSWORD)
  made=""
  [ -n "$API_KEY" ] || { API_KEY=$(openssl rand -hex 32); made+="API_KEY "; }
  [ -n "$JWT_SECRET" ] || { JWT_SECRET=$(openssl rand -hex 32); made+="JWT "; }
  [ -n "$INVITE_SECRET" ] || { INVITE_SECRET=$(openssl rand -hex 32); made+="INVITE "; }
  [ -n "$REPL_PASSWORD" ] || { REPL_PASSWORD=$(openssl rand -hex 24); made+="REPLICATION "; }
  VPC_CIDR=${STAGE3_VPC_CIDR:-$(aws ec2 describe-vpcs --filters Name=is-default,Values=true \
    --query 'Vpcs[0].CidrBlock' --output text 2>/dev/null || echo 172.31.0.0/16)}
  step_end ok "새로 만든 것: ${made:-없음} · 앱 대역 $VPC_CIDR"

  for role in app ingest; do
    for n in 1 2; do
      if [ "$role" = app ]; then ip=$(app_public_ip "$n"); else ip=$(ingest_public_ip "$n"); fi
      step_begin "files.$role-$n"
      rsh "$ip" "mkdir -p $REMOTE"
      rcopy "$ip" "$DEPLOY" "$REMOTE" compose.app.yaml
      render_service_env "$role" "$n" | remote_put "$ip" "$REMOTE/.env" 600 | sed 's/^/    | /'
      step_end ok
    done
  done

  for n in 1 2; do
    ip=$(db_public_ip "$n")
    step_begin "files.db-$n"
    rsh "$ip" "mkdir -p $REMOTE/postgres-exporter"
    rcopy "$ip" "$DEPLOY" "$REMOTE" compose.db.yaml postgres
    # 컨테이너 안 postgres 사용자가 진입점 · 초기화 스크립트를 읽어야 한다(체크아웃이 umask 077 이면 0700 이다)
    rsh "$ip" "chmod -R u+rwX,go+rX $REMOTE/postgres && chmod 0755 $REMOTE/postgres/entrypoint.sh $REMOTE/postgres/initdb/*.sh"
    render_queries | remote_put "$ip" "$REMOTE/postgres-exporter/queries.yaml" 644 | sed 's/^/    | /'
    render_db_env "$n" | remote_put "$ip" "$REMOTE/.env" 600 | sed 's/^/    | /'
    step_end ok
  done

  for k in 1 2; do
    ip=$(broker_public_ip "$k")
    step_begin "files.broker-$k"
    rsh "$ip" "mkdir -p $REMOTE/certs"
    rcopy "$ip" "$DEPLOY/broker" "$REMOTE" compose.broker.yaml cert-sync.sh failover.sh systemd
    rsh "$ip" "command -v mosquitto_sub >/dev/null || { sudo -n apt-get update -q && sudo -n DEBIAN_FRONTEND=noninteractive apt-get install -y -q mosquitto-clients; }
      sudo -n install -d -m 0755 /etc/stage3 /usr/local/lib/stage3
      echo 'net.ipv4.ip_unprivileged_port_start=443' | sudo -n tee /etc/sysctl.d/60-stage3-broker.conf >/dev/null
      sudo -n sysctl -q -p /etc/sysctl.d/60-stage3-broker.conf
      sudo -n install -m 0755 $REMOTE/cert-sync.sh $REMOTE/failover.sh /usr/local/lib/stage3/
      sudo -n install -m 0644 $REMOTE/systemd/stage3-failover.service $REMOTE/systemd/stage3-cert-sync.service $REMOTE/systemd/stage3-cert-sync.timer /etc/systemd/system/
      sudo -n systemctl daemon-reload
      cd $REMOTE && docker compose -f compose.broker.yaml pull -q"
    render_broker_env "$k" | remote_put "$ip" /etc/stage3/broker.env 644 1 | sed 's/^/    | /'
    step_end ok
  done
fi

# ── pg-primary ───────────────────────────────────────────────
if want pg-primary; then
  step_begin pg-primary "db-1"
  rsh "$db1" "$(remote_db_compose) up -d --wait --wait-timeout 300 postgres
    $(remote_db_compose) up -d node-exporter postgres-exporter" 2>&1 | sed 's/^/    | /'
  [ "$(psql_on "$db1" "SELECT pg_is_in_recovery()")" = f ] || { step_end fail; die "db-1 postgres 가 주가 아니다"; }
  step_end ok "$(psql_on "$db1" "SELECT 'max_connections=' || current_setting('max_connections') || ' · replicator=' || count(*) FROM pg_roles WHERE rolname='replicator'")"
fi

# ── pg-replica ───────────────────────────────────────────────
if want pg-replica; then
  step_begin pg-replica "db-2 — pg_basebackup"
  rsh "$db2" "$(remote_db_compose) up -d --wait --wait-timeout 900 postgres
    $(remote_db_compose) up -d node-exporter postgres-exporter" 2>&1 | sed 's/^/    | /'
  [ "$(psql_on "$db2" "SELECT pg_is_in_recovery()")" = t ] || { step_end fail; die "db-2 postgres 가 복제본이 아니다"; }
  rep=""
  for _ in $(seq 1 30); do
    rep=$(psql_on "$db1" "SELECT string_agg(host(client_addr) || ' ' || state, ', ') FROM pg_stat_replication" || true)
    [[ "$rep" == *streaming* ]] && break
    sleep 2
  done
  [[ "$rep" == *streaming* ]] || { step_end fail "$rep"; die "db-1 에 streaming 복제가 안 보인다"; }
  step_end ok "db-1 pg_stat_replication: $rep · 슬롯 $(psql_on "$db1" "SELECT string_agg(slot_name || ' active=' || active, ', ') FROM pg_replication_slots")"
fi

# ── migrate ──────────────────────────────────────────────────
if want migrate; then
  step_begin migrate "db-1 일회성 컨테이너"
  rsh "$db1" "$(remote_ecr_login)
    $(remote_db_compose "$TAG") run --rm -T migrate" 2>&1 |
    sed 's/^/    | /'
  step_end ok
fi

# ── brokers ──────────────────────────────────────────────────
if want brokers; then
  holder=$(aws ec2 describe-addresses --allocation-ids "$(out .elastic_ip_allocation_id)" \
    --query 'Addresses[0].InstanceId' --output text)
  first=1
  [ "$holder" = "$(out '.brokers["2"].instance_id')" ] && first=2
  for k in "$first" $((3 - first)); do
    ip=$(broker_public_ip "$k")
    step_begin "broker-$k" "$([ "$k" = "$first" ] && echo '주 — 인증서 받기' || echo '대기 — S3 에서 내려받기')"
    rsh "$ip" "sudo -n systemctl start stage3-cert-sync.service || true
      sudo -n journalctl -u stage3-cert-sync.service -n 15 --no-pager -o cat
      sudo -n test -s $REMOTE/certs/fullchain.pem || { echo 'CERT_MISSING — 443 을 못 연다'; exit 1; }
      cd $REMOTE && docker compose -f compose.broker.yaml up -d --remove-orphans
      sudo -n systemctl enable --now stage3-cert-sync.timer" 2>&1 | sed 's/^/    | /' ||
      { step_end fail; die "broker-$k 에 인증서가 없다 — 주에서 sudo journalctl -u stage3-cert-sync 를 본다"; }
    step_end ok
  done
fi

# ── apps ─────────────────────────────────────────────────────
if want apps; then
  for n in 1 2; do
    ip=$(app_public_ip "$n")
    step_begin "apps.app-$n" "$TAG · $STAGE3_APP_SERVICES"
    # 예전 배치(앱 EC2 에 수신 · 저장)가 남아 있으면 지운다 — 수집 EC2 보다 먼저 해야 수신 세션이 겹치지 않는다
    rsh "$ip" "$(remote_ecr_login)
      $(remote_compose "$TAG") up -d --no-deps --wait --wait-timeout 300 $STAGE3_APP_SERVICES
      $(remote_compose "$TAG") rm -sf $STAGE3_INGEST_SERVICES
      $(remote_compose "$TAG") up -d --no-deps node-exporter
      curl -fsS -o /dev/null -m 5 http://127.0.0.1:8000$STAGE3_HEALTH_PATH && echo HEALTH_OK" 2>&1 | sed 's/^/    | /' ||
      { step_end fail; die "app-$n 앱이 안 떴다"; }
    step_end ok
  done
  TG_ARN=$(out .target_group_arn)
  for n in 1 2; do
    step_begin "apps.alb-$n" "target-in-service"
    aws elbv2 wait target-in-service --target-group-arn "$TG_ARN" --targets "Id=$(app_instance_id "$n"),Port=8000" ||
      { step_end fail; die "app-$n 이 ALB 에서 healthy 가 안 된다"; }
    step_end ok
  done
  for n in 1 2; do
    ip=$(ingest_public_ip "$n")
    step_begin "apps.ingest-$n" "$TAG · $STAGE3_INGEST_SERVICES"
    rsh "$ip" "$(remote_ecr_login)
      $(remote_compose "$TAG") up -d --no-deps --wait --wait-timeout 300 $STAGE3_INGEST_SERVICES
      $(remote_compose "$TAG") up -d --no-deps node-exporter
      for c in $STAGE3_INGEST_CONTAINERS; do docker inspect -f \"\$c {{.State.Running}} {{.RestartCount}}\" \"\$c\"; done" 2>&1 |
      sed 's/^/    | /' || { step_end fail; die "ingest-$n 수신 · 저장이 안 떴다"; }
    step_end ok
  done
fi

# ── failover ─────────────────────────────────────────────────
if want failover; then
  for k in 1 2; do
    ip=$(broker_public_ip "$k")
    step_begin "failover.broker-$k"
    rsh "$ip" "sudo -n systemctl enable --now stage3-failover.service
      sudo -n /usr/local/lib/stage3/failover.sh probe" 2>&1 | sed 's/^/    | /'
    step_end ok
  done
fi

# ── check ────────────────────────────────────────────────────
if want check; then
  step_begin check
  log "복제: $(psql_on "$db1" "SELECT coalesce(string_agg(host(client_addr) || ' ' || state || ' lag=' || coalesce(replay_lag::text,'0'), ', '), '없음') FROM pg_stat_replication" || echo '?')"
  log "대상 그룹: $(aws elbv2 describe-target-health --target-group-arn "$(out .target_group_arn)" \
    --query 'TargetHealthDescriptions[].[Target.Id,TargetHealth.State]' --output text | tr '\t\n' '= ' || echo '?')"
  log "사설 레코드: $(aws route53 list-resource-record-sets --hosted-zone-id "$(out .private_zone_id)" \
    --query "ResourceRecordSets[?Type=='A'].[Name,ResourceRecords[0].Value]" --output text | tr '\t\n' '= ' || echo '?') (DB 1번 $(db_private_ip 1) · 2번 $(db_private_ip 2))"
  ingest_ok=1
  for n in 1 2; do
    st=$(rsh "$(ingest_public_ip "$n")" "for c in $STAGE3_INGEST_CONTAINERS; do docker inspect -f \"\$c {{.State.Running}}\" \"\$c\" 2>/dev/null || echo \"\$c 없음\"; done" | tr '\n' ' ' || echo '?')
    log "수집 ingest-$n: $st"
    [[ "$st" == *" true "*" true "* ]] || ingest_ok=""
  done
  for n in 1 2; do
    left=$(rsh "$(app_public_ip "$n")" "docker ps --format '{{.Names}}' | grep -E '^tempio-(receiver|store-worker|postgres)\$' | tr '\n' ' '" || true)
    [ -z "$left" ] || log "앱 app-$n 에 예전 배치 컨테이너가 남아 있다: $left"
  done
  mqtt_host=$(out .mqtt_host)
  code=$(curl -sS -o /dev/null -m 5 -w '%{http_code}' --http1.1 \
    -H 'Connection: Upgrade' -H 'Upgrade: websocket' -H 'Sec-WebSocket-Version: 13' \
    -H 'Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==' -H 'Sec-WebSocket-Protocol: mqtt' \
    "https://$mqtt_host/mqtt" 2>/dev/null || true)
  log "공개 WSS https://$mqtt_host/mqtt → $code (101 이어야 한다)"
  chain=$(openssl s_client -connect "$mqtt_host:443" -servername "$mqtt_host" -showcerts </dev/null 2>/dev/null |
    grep -E '^ *[0-9]+ s:|^ *i:' | tr -s ' ' | tr '\n' ' ' || true)
  log "공개 WSS 사슬: ${chain:-?}"
  api=$(curl -sS -o /dev/null -m 10 -w '%{http_code}' "https://$(out .api_host)$STAGE3_HEALTH_PATH" || true)
  log "공개 API https://$(out .api_host)$STAGE3_HEALTH_PATH → $api"
  [ "$code" = 101 ] && [ "$api" = 200 ] && [ -n "$ingest_ok" ] ||
    { step_end fail; die "공개 WSS($code) · 공개 API($api) · 수집 컨테이너 중 하나가 안 됐다"; }
  step_end ok
fi

log "BOOTSTRAP_DONE"

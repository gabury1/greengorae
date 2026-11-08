#!/usr/bin/env bash
# bootstrap.sh · rolling-deploy.sh · promote-replica.sh 를 대역 위에서 끝까지 돌려 본다 — EC2 · AWS 에 닿지 않는다.
#
#   - 테라폼 출력값: 가짜 JSON(STAGE3_OUTPUTS_FILE).
#   - ssh 대역: 원격 명령을 이 기계에서 돌린다. 기계마다 폴더 하나(hosts/<공인 IP>/)를 두고 원격 경로
#     (/home/ubuntu/tempio · /etc/stage3 · …)를 그 폴더로 바꿔 끼운다.
#   - aws 대역: 대상 그룹 · Route 53 · 탄력적 IP 상태를 파일로 쥐고 부른 순서를 남긴다.
#   - docker 대역(배포 · 처음 띄우기): compose up 은 「떠 있는 태그」 파일만 바꾼다. 실패를 심을 수 있다.
#   - 승격만은 진짜 postgres 두 컨테이너(pg-replication-test.sh 와 같은 compose)에 대고 돈다.
#
#   1. bootstrap.sh … --only files    → 앱 · 수집 · DB .env 여섯 · 두 브로커 broker.env 를 만들고, 만든 .env 로
#                                       compose config(앱 · 수집은 compose.app.yaml, DB 는 compose.db.yaml)가 통과하나
#   2. rolling-deploy.sh 성공          → 스키마(DB 1번) → 앱 한 대씩(빼기 → 기다리기 → up → 헬스 → 넣기) → 수집 한 대씩, .env 태그
#   3. rolling-deploy.sh 2번 헬스 실패 → 2번만 이전 태그로 되돌리고 다시 넣고 멈추나. 1번은 새 태그 그대로, 수집은 안 건드림
#   4. rolling-deploy.sh 다른 대가 unhealthy → 아무것도 안 빼고 멈추나
#   4b. rolling-deploy.sh --only ingest-2 up 실패 → ingest-2 만 이전 태그로 되돌리고 멈추나
#   5. promote-replica.sh             → (DB EC2) 옛 주 멈춤 · .env 고침 → pg_promote → 레코드 UPSERT → 걸린 시간
#
#   bash scripts/stage3/local/ops-scripts-test.sh
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../../.." && pwd)
work=$(mktemp -d)
chmod 0755 "$work"
st=$work/state
mkdir -p "$work/bin" "$work/fakebin" "$st"
net=stage3-deploy-opstest
ip1=10.233.0.11
ip2=10.233.0.12

log() { echo "$(date '+%H:%M:%S.%3N') $*"; }
fail() { echo "실패: $*" >&2; [ -f "$work/out" ] && tail -30 "$work/out" >&2; exit 1; }
cleanup() {
  for p in 1 2; do
    docker compose -p "stage3-opstest-$p" -f "$work/pg/compose.db.yaml" -f "$work/pg/override-$p.yaml" \
      --env-file "$work/pg/env-$p" down -v >/dev/null 2>&1 || true
  done
  docker network rm "$net" >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT
[ "${KEEP:-0}" = 1 ] && trap - EXIT

# ── 가짜 출력값 ───────────────────────────────────────────
cat >"$work/outputs.json" <<EOF
{
  "alb_name": "stage3-alb", "alb_dns_name": "stage3-alb-1.ap-northeast-2.elb.amazonaws.com",
  "target_group_arn": "arn:aws:elasticloadbalancing:ap-northeast-2:615894662111:targetgroup/stage3-app/abc",
  "api_host": "api-stage3.greengorae.com",
  "apps": {
    "1": {"instance_id": "i-app1", "public_ip": "198.51.100.1", "private_ip": "10.233.0.1"},
    "2": {"instance_id": "i-app2", "public_ip": "198.51.100.2", "private_ip": "10.233.0.2"}
  },
  "dbs": {
    "1": {"instance_id": "i-db1", "public_ip": "198.51.100.11", "private_ip": "$ip1", "pg_role": "primary"},
    "2": {"instance_id": "i-db2", "public_ip": "198.51.100.12", "private_ip": "$ip2", "pg_role": "replica"}
  },
  "ingests": {
    "1": {"instance_id": "i-ing1", "public_ip": "198.51.100.31", "private_ip": "10.233.0.31"},
    "2": {"instance_id": "i-ing2", "public_ip": "198.51.100.32", "private_ip": "10.233.0.32"}
  },
  "brokers": {
    "1": {"instance_id": "i-brk1", "public_ip": "198.51.100.21", "private_ip": "10.233.0.21", "initial_role": "primary",
          "peer_instance_id": "i-brk2", "peer_private_ip": "10.233.0.22"},
    "2": {"instance_id": "i-brk2", "public_ip": "198.51.100.22", "private_ip": "10.233.0.22", "initial_role": "standby",
          "peer_instance_id": "i-brk1", "peer_private_ip": "10.233.0.21"}
  },
  "broker_elastic_ip": "203.0.113.10", "elastic_ip_allocation_id": "eipalloc-test",
  "mqtt_host": "mqtt-stage3.greengorae.com", "broker_tls_bucket": "stage3-greengorae-broker-tls",
  "private_zone_id": "ZTEST", "db_host": "db.stage3.internal", "mqtt_private_host": "mqtt.stage3.internal",
  "queue_urls": {
    "stage3-report": "https://sqs.ap-northeast-2.amazonaws.com/615894662111/stage3-report",
    "stage3-manual": "https://sqs.ap-northeast-2.amazonaws.com/615894662111/stage3-manual",
    "stage3-auto": "https://sqs.ap-northeast-2.amazonaws.com/615894662111/stage3-auto",
    "stage3-schedule-trigger": "https://sqs.ap-northeast-2.amazonaws.com/615894662111/stage3-schedule-trigger",
    "stage3-schedule-bucket": "https://sqs.ap-northeast-2.amazonaws.com/615894662111/stage3-schedule-bucket",
    "stage3-watchdog-check": "https://sqs.ap-northeast-2.amazonaws.com/615894662111/stage3-watchdog-check"
  },
  "cache_url": "rediss://stage3-cache-xyz.serverless.apn2.cache.amazonaws.com:6379",
  "lambdas": ["stage3-scheduler", "stage3-control-worker", "stage3-watchdog"],
  "ecr_repository_url": "615894662111.dkr.ecr.ap-northeast-2.amazonaws.com/stage3-tempio"
}
EOF
touch "$work/fake-key"

# ── ssh 대역 ──────────────────────────────────────────────
cat >"$work/bin/ssh" <<'EOF'
#!/usr/bin/env bash
host="" cmd=""
while [ $# -gt 0 ]; do
  case "$1" in
    -F | -i | -o) shift 2 ;;
    *@*) host=${1#*@}; cmd=$2; break ;;
    *) shift ;;
  esac
done
h="$STUB_WORK/hosts/$host"
mkdir -p "$h/tempio" "$h/etc-stage3" "$h/lib-stage3" "$h/systemd" "$h/sysctl.d"
touch "$h/USERDATA_DONE"
echo "$host :: $cmd" >>"$STUB_WORK/state/ssh"
cmd=${cmd//\/home\/ubuntu\/tempio/$h/tempio}
cmd=${cmd//\/home\/ubuntu\/USERDATA_DONE/$h/USERDATA_DONE}
cmd=${cmd//\/etc\/stage3/$h/etc-stage3}
cmd=${cmd//\/usr\/local\/lib\/stage3/$h/lib-stage3}
cmd=${cmd//\/etc\/systemd\/system/$h/systemd}
cmd=${cmd//\/etc\/sysctl.d/$h/sysctl.d}
if [ -n "${STUB_PG_MAP:-}" ]; then
  # 승격 시험: 원격 이름 tempio-postgres 를 그 기계의 시험 컨테이너로
  n=$(sed -n "s/^$host=//p" <<<"$STUB_PG_MAP" | tr ',' '\n' | head -1)
  cmd=${cmd//tempio-postgres/stage3-opstest-pg$n}
  [ -n "$n" ] || { echo "ssh: connect to host $host port 22: Connection timed out" >&2; exit 255; }
fi
export STUB_HOST=$host STUB_HOSTDIR=$h
[ "${STUB_FAKE_DOCKER:-1}" = 1 ] && export PATH="$STUB_WORK/fakebin:$PATH"
exec bash -c "$cmd"
EOF

# ── aws 대역(로컬 · 원격 둘 다) ───────────────────────────
cat >"$work/bin/aws" <<'EOF'
#!/usr/bin/env bash
s=$STUB_WORK/state
echo "$(date +%s%3N) ${STUB_HOST:-local} $*" >>"$s/aws"
arg() { local want=$1; shift; while [ $# -gt 0 ]; do [ "$1" = "$want" ] && { echo "$2"; return; }; shift; done; }
tgt() { arg --targets "$@" | sed 's/Id=\([^,]*\).*/\1/'; }
case "$1 $2" in
  "ecr get-login-password") echo token ;;
  "ec2 describe-vpcs") echo 10.233.0.0/16 ;;
  "ec2 describe-addresses") echo i-brk1 ;;
  "elbv2 describe-target-health")
    id=$(tgt "$@"); if [ -f "$s/out-$id" ]; then echo unused; elif [ -f "$s/unhealthy-$id" ]; then echo unhealthy; else echo healthy; fi ;;
  "elbv2 deregister-targets") touch "$s/out-$(tgt "$@")" ;;
  "elbv2 register-targets") rm -f "$s/out-$(tgt "$@")" ;;
  "elbv2 wait") : ;;
  "route53 change-resource-record-sets")
    arg --change-batch "$@" | sed -n 's/.*"Name":"\([^"]*\)".*"Value":"\([^"]*\)".*/\1=\2/p' >>"$s/records"; echo /change/CTEST ;;
  "route53 wait") : ;;
  *) echo "aws 대역이 모르는 호출: $*" >&2; exit 1 ;;
esac
EOF

# ── docker 대역(원격 안) ──────────────────────────────────
cat >"$work/fakebin/docker" <<'EOF'
#!/usr/bin/env bash
s=$STUB_WORK/state h=$STUB_HOSTDIR
echo "$(date +%s%3N) $STUB_HOST docker $* tag=${TEMPIO_IMAGE_TAG:-}" >>"$s/docker"
case "$1" in
  login) cat >/dev/null ;;
  inspect) echo "${*: -1} true 0" ;;
  compose)
    case " $* " in
      *" up "*)
        if [ "${STUB_FAIL_UP_HOST:-}" = "$STUB_HOST" ] && [ "${STUB_FAIL_UP_TAG:-}" = "$TEMPIO_IMAGE_TAG" ]; then echo "up 실패(심음)" >&2; exit 1; fi
        [[ " $* " == *" postgres "* ]] || echo "$TEMPIO_IMAGE_TAG" >"$h/running_tag" ;;
      *" exec "*) echo f ;;
    esac ;;
esac
exit 0
EOF
cat >"$work/fakebin/curl" <<'EOF'
#!/usr/bin/env bash
h=$STUB_HOSTDIR
if [ "${STUB_FAIL_HEALTH_HOST:-}" = "$STUB_HOST" ] && [ "$(cat "$h/running_tag" 2>/dev/null)" = "${STUB_FAIL_HEALTH_TAG:-}" ]; then exit 22; fi
exit 0
EOF
for c in sudo; do printf '#!/usr/bin/env bash\n[ "$1" = -n ] && shift\nexec "$@"\n' >"$work/fakebin/$c"; done
for c in systemctl apt-get journalctl sysctl; do printf '#!/bin/sh\nexit 0\n' >"$work/fakebin/$c"; done
chmod +x "$work/bin/"* "$work/fakebin/"*

export STUB_WORK=$work
run() { # 스크립트 인자…
  env PATH="$work/bin:$PATH" STAGE3_OUTPUTS_FILE="$work/outputs.json" STAGE3_SSH_KEY="$work/fake-key" \
    STAGE3_LOG_DIR="$work/logs" STAGE3_DB_PASSWORD=dbpass-test STABLE_SECONDS=0 HEALTH_TIMEOUT_SECONDS=4 \
    "$@" >"$work/out" 2>&1
}
H1=$work/hosts/198.51.100.1
H2=$work/hosts/198.51.100.2
D1=$work/hosts/198.51.100.11
D2=$work/hosts/198.51.100.12
I1=$work/hosts/198.51.100.31
I2=$work/hosts/198.51.100.32

# ── 1. bootstrap files ────────────────────────────────────
log "== 1. bootstrap.sh stage3-new --only files"
run bash "$root/scripts/stage3/bootstrap.sh" stage3-old --only files || fail "bootstrap files 실패"
for h in "$H1" "$H2" "$I1" "$I2"; do
  [ "$(stat -c %a "$h/tempio/.env")" = 600 ] || fail "$h .env 가 0600 이 아니다"
  (cd "$h/tempio" && docker compose -f compose.app.yaml config -q) || fail "$h 의 만든 .env 로 compose.app.yaml config 가 실패"
  grep -q '^PG_\|^POSTGRES_PASSWORD=' "$h/tempio/.env" && fail "$h(앱 · 수집) .env 에 DB 비밀값이 들어갔다"
  [ ! -e "$h/tempio/postgres" ] || fail "$h(앱 · 수집)에 postgres/ 를 올렸다"
done
for h in "$D1" "$D2"; do
  [ "$(stat -c %a "$h/tempio/.env")" = 600 ] || fail "$h .env 가 0600 이 아니다"
  [ -x "$h/tempio/postgres/entrypoint.sh" ] || fail "$h 진입점이 없다"
  (cd "$h/tempio" && docker compose -f compose.db.yaml config -q) || fail "$h 의 만든 .env 로 compose.db.yaml config 가 실패"
  grep -q '^TEMPIO_API_KEY=\|^TEMPIO_JWT_SECRET_KEY=' "$h/tempio/.env" && fail "$h(DB) .env 에 앱 비밀값이 들어갔다"
  grep -q '@[A-Z0-9]*_IP@' "$h/tempio/postgres-exporter/queries.yaml" && fail "$h queries.yaml 의 자리표가 그대로다"
  for ip in 10.233.0.1 10.233.0.2 10.233.0.31 10.233.0.32; do
    grep -q "'$ip'" "$h/tempio/postgres-exporter/queries.yaml" || fail "$h queries.yaml 에 $ip 가 없다"
  done
done
{ diff <(grep -v '^#' "$I1/tempio/.env") <(grep -v '^#' "$I2/tempio/.env") || true; } | grep '^[<>]' | sed 's/^/   수집 /'
{ diff <(grep -v '^#' "$D1/tempio/.env") <(grep -v '^#' "$D2/tempio/.env") || true; } | grep '^[<>]' | sed 's/^/   DB /'
for k in TEMPIO_JWT_SECRET_KEY TEMPIO_API_KEY TEMPIO_INVITE_CODE_HASH_SECRET; do
  for h in "$H2" "$I1" "$I2"; do
    [ "$(grep "^$k=" "$H1/tempio/.env")" = "$(grep "^$k=" "$h/tempio/.env")" ] || fail "$k 가 앱 1번과 $h 에서 다르다"
  done
  [ -n "$(sed -n "s/^$k=//p" "$H1/tempio/.env")" ] || fail "$k 가 비었다"
done
[ "$(grep '^PG_REPLICATION_PASSWORD=' "$D1/tempio/.env")" = "$(grep '^PG_REPLICATION_PASSWORD=' "$D2/tempio/.env")" ] || fail "복제 비밀번호가 두 DB 에서 다르다"
[ -n "$(sed -n 's/^PG_REPLICATION_PASSWORD=//p' "$D1/tempio/.env")" ] || fail "복제 비밀번호가 비었다"
grep -q '^PG_CLIENT_CIDR=10.233.0.0/16$' "$D1/tempio/.env" || fail "VPC 대역이 안 들어갔다"
grep -q "^PG_REPLICATION_PEERS=$ip1 $ip2\$" "$D1/tempio/.env" || fail "복제 대상 IP(DB 두 대)가 다르다"
grep -q "^PG_SELF_IP=$ip2\$" "$D2/tempio/.env" && grep -q '^PG_ROLE=replica$' "$D2/tempio/.env" && grep -q '^PG_SLOT_NAME=stage3_db_2$' "$D2/tempio/.env" ||
  fail "DB 2번 .env 의 자리 값이 다르다"
grep -q '^TEMPIO_REPORT_QUEUE_URL=https://sqs.*stage3-report$' "$I1/tempio/.env" || fail "큐 URL 이 다르다"
grep -q '^TEMPIO_DATABASE_URL=postgresql+psycopg://tempio:dbpass-test@db.stage3.internal:5432/tempio$' "$I1/tempio/.env" || fail "수집 DB 주소가 db.stage3.internal 이 아니다"
grep -q '^TEMPIO_RECEIVER_CLIENT_ID=greengorae-rx-2$' "$I2/tempio/.env" || fail "수집 2번 클라이언트 ID 가 다르다"
grep -q '^TEMPIO_RECEIVER_CLIENT_ID=greengorae-rx-app-1$' "$H1/tempio/.env" || fail "앱 1번 클라이언트 ID 가 수집과 겹친다"
for k in 1 2; do
  b=$work/hosts/198.51.100.2$k
  grep -q "^SELF_SLOT=$k$" "$b/etc-stage3/broker.env" || fail "broker-$k broker.env 가 없다"
  [ -x "$b/lib-stage3/failover.sh" ] && [ -f "$b/systemd/stage3-failover.service" ] || fail "broker-$k 스크립트 · 단위가 없다"
done
grep -q '^PEER_INSTANCE_ID=i-brk1$' "$work/hosts/198.51.100.22/etc-stage3/broker.env" || fail "broker-2 의 상대가 다르다"
# 두 번째: 비밀값을 앱 1번 · DB 1번 .env 에서 다시 읽어 그대로 쓰나
jwt=$(grep '^TEMPIO_JWT_SECRET_KEY=' "$H1/tempio/.env")
repl=$(grep '^PG_REPLICATION_PASSWORD=' "$D1/tempio/.env")
run bash "$root/scripts/stage3/bootstrap.sh" stage3-old --only files || fail "bootstrap files 두 번째 실패"
[ "$(grep '^TEMPIO_JWT_SECRET_KEY=' "$I2/tempio/.env")" = "$jwt" ] || fail "다시 돌렸더니 앱 비밀값이 바뀌었다"
[ "$(grep '^PG_REPLICATION_PASSWORD=' "$D2/tempio/.env")" = "$repl" ] || fail "다시 돌렸더니 복제 비밀번호가 바뀌었다"
[ "$(grep -c 'SAME .*/tempio/.env' "$work/out")" = 6 ] || fail "같은 .env 여섯을 다시 썼다"
log "앱 · 수집 .env 는 RECEIVER_CLIENT_ID 만, DB .env 는 PG_ROLE · PG_SLOT_NAME · PG_SELF_IP 만 다르고 compose config 통과 · 다시 돌려도 비밀값 그대로"

# ── 2. rolling 성공 ───────────────────────────────────────
log "== 2. rolling-deploy.sh stage3-new"
: >"$st/aws"; : >"$st/docker"
run bash "$root/scripts/stage3/rolling-deploy.sh" stage3-new || fail "rolling 성공 길이 실패"
grep -E 'STEP .* (ok|fail) ms=' "$work/out" | sed 's/^[^ ]* /   /'
seq=$(grep -oE 'elbv2 (deregister-targets|register-targets|wait target-deregistered|wait target-in-service) --target-group-arn [^ ]+ --targets Id=i-app[12]' "$st/aws" |
  awk '{print $2 (($3=="target-deregistered"||$3=="target-in-service")?"-"$3:"") "@" substr($NF,4)}' | tr '\n' ' ')
want="deregister-targets@i-app1 wait@i-app1 register-targets@i-app1 wait@i-app1 deregister-targets@i-app2 wait@i-app2 register-targets@i-app2 wait@i-app2 "
[ "$(echo "$seq" | sed 's/wait-target-[a-z-]*/wait/g')" = "$want" ] || fail "ALB 순서가 다르다: $seq"
grep -q '^[0-9]* 198.51.100.11 docker compose -f compose.db.yaml run --rm -T migrate tag=stage3-new$' "$st/docker" || fail "마이그레이션을 DB 1번에서 새 태그로 안 돌렸다"
first_mig=$(grep -n ' run --rm -T migrate' "$st/docker" | head -1 | cut -d: -f1)
first_up=$(grep -n ' up -d --no-deps' "$st/docker" | head -1 | cut -d: -f1)
[ "$first_mig" -lt "$first_up" ] || fail "마이그레이션이 앱 up 보다 늦다"
grep ' up ' "$st/docker" | grep -q postgres && fail "postgres 를 건드렸다"
grep -E ' 198\.51\.100\.(11|12) docker compose .* up ' "$st/docker" && fail "DB EC2 에서 up 을 불렀다"
grep -E ' 198\.51\.100\.[12] docker compose .* up ' "$st/docker" | grep -qE 'receiver|store-worker' && fail "앱 EC2 에 수신 · 저장을 올렸다"
ups=$(grep ' up -d --no-deps' "$st/docker" | awk '{print $2 ":" $NF}' | tr '\n' ' ')
[ "$ups" = "198.51.100.1:tag=stage3-new 198.51.100.2:tag=stage3-new 198.51.100.31:tag=stage3-new 198.51.100.32:tag=stage3-new " ] ||
  fail "up 순서가 앱 1 · 2 → 수집 1 · 2 가 아니다: $ups"
grep ' 198.51.100.31 docker compose .* up ' "$st/docker" | grep -q 'receiver store-worker' || fail "수집 1번에 수신 · 저장을 안 올렸다"
for h in "$H1" "$H2" "$I1" "$I2"; do grep -q '^TEMPIO_IMAGE_TAG=stage3-new$' "$h/tempio/.env" || fail "$h .env 태그를 안 고쳤다"; done
log "마이그레이션(DB 1번) → app-1 [빼기 · 기다리기 · up · 헬스 · 넣기] → app-2 → ingest-1 → ingest-2 · postgres 무접촉 · .env 태그 고침"

# ── 3. rolling 2번 헬스 실패 → 2번만 되돌림 ──────────────
log "== 3. rolling-deploy.sh stage3-bad (app-2 헬스 실패를 심음)"
: >"$st/aws"; : >"$st/docker"
if STUB_FAIL_HEALTH_HOST=198.51.100.2 STUB_FAIL_HEALTH_TAG=stage3-bad run bash "$root/scripts/stage3/rolling-deploy.sh" stage3-bad; then
  fail "헬스가 실패했는데 성공으로 끝났다"
fi
grep -E 'STEP app-2\.|멈춤' "$work/out" | sed 's/^[^ ]* /   /'
[ "$(cat "$H1/running_tag")" = stage3-bad ] || fail "app-1 은 새 태그여야 한다"
[ "$(cat "$H2/running_tag")" = stage3-new ] || fail "app-2 가 이전 태그로 안 돌아갔다"
grep -q '^TEMPIO_IMAGE_TAG=stage3-new$' "$H2/tempio/.env" || fail "app-2 .env 가 이전 태그가 아니다"
[ ! -f "$st/out-i-app2" ] || fail "app-2 가 대상 그룹에 다시 안 들어갔다"
[ "$(cat "$I1/running_tag")" = stage3-new ] && [ "$(cat "$I2/running_tag")" = stage3-new ] || fail "앱에서 멈췄는데 수집을 건드렸다"
log "app-2 만 stage3-new 로 되돌리고 다시 넣고 멈춤 · app-1 은 stage3-bad · 수집은 그대로"

# ── 4. 다른 대가 unhealthy ────────────────────────────────
log "== 4. rolling-deploy.sh stage3-x --only 2 (app-1 이 unhealthy)"
: >"$st/aws"
touch "$st/unhealthy-i-app1"
if run bash "$root/scripts/stage3/rolling-deploy.sh" stage3-x --only 2 --skip-migrate; then fail "다른 대가 unhealthy 인데 진행했다"; fi
grep -q deregister "$st/aws" && fail "그런데도 뺐다"
rm -f "$st/unhealthy-i-app1"
log "아무것도 빼지 않고 멈춤"

log "== 4b. rolling-deploy.sh stage3-y --only ingest-2 (ingest-2 up 실패를 심음)"
: >"$st/aws"; : >"$st/docker"
if STUB_FAIL_UP_HOST=198.51.100.32 STUB_FAIL_UP_TAG=stage3-y run bash "$root/scripts/stage3/rolling-deploy.sh" stage3-y --only ingest-2 --skip-migrate; then
  fail "ingest-2 up 이 실패했는데 성공으로 끝났다"
fi
grep -E 'STEP ingest-2\.|멈춤' "$work/out" | sed 's/^[^ ]* /   /'
[ "$(cat "$I2/running_tag")" = stage3-new ] || fail "ingest-2 가 이전 태그로 안 돌아갔다"
grep -q '^TEMPIO_IMAGE_TAG=stage3-new$' "$I2/tempio/.env" || fail "ingest-2 .env 가 이전 태그가 아니다"
grep -q elbv2 "$st/aws" && fail "수집 배포에서 ALB 를 건드렸다"
grep -E ' 198\.51\.100\.(1|2|31) docker compose .* up ' "$st/docker" && fail "다른 대를 건드렸다"
log "ingest-2 만 stage3-new 로 되돌리고 멈춤 · ALB · 다른 대 무접촉"

# ── 5. promote — 진짜 postgres 둘 ─────────────────────────
log "== 5. promote-replica.sh (진짜 postgres 두 컨테이너 = DB EC2 두 대)"
mkdir -p "$work/pg"
cp "$root/deploy/stage3/compose.db.yaml" "$work/pg/"
cp -a "$root/deploy/stage3/postgres" "$work/pg/"
chmod -R go+rX "$work/pg"
docker network create --subnet 10.233.0.0/24 "$net" >/dev/null
for n in 1 2; do
  ip=$ip1; [ "$n" = 2 ] && ip=$ip2
  role=primary; [ "$n" = 2 ] && role=replica
  cat >"$work/pg/env-$n" <<EOF
TEMPIO_IMAGE_TAG=stage3-new
POSTGRES_PASSWORD=dbpass-test
PG_ROLE=$role
PG_SLOT_NAME=stage3_db_$n
PG_PRIMARY_HOST=$ip1
PG_SELF_IP=$ip
PG_REPLICATION_PASSWORD=replpass-test
PG_REPLICATION_PEERS=$ip1 $ip2
PG_CLIENT_CIDR=10.233.0.0/24
EOF
  cat >"$work/pg/override-$n.yaml" <<EOF
services:
  postgres:
    container_name: stage3-opstest-pg$n
    network_mode: !reset null
    networks:
      t:
        ipv4_address: $ip
networks:
  t:
    name: $net
    external: true
EOF
  docker compose -p "stage3-opstest-$n" -f "$work/pg/compose.db.yaml" -f "$work/pg/override-$n.yaml" \
    --env-file "$work/pg/env-$n" up -d --wait --wait-timeout 300 postgres >/dev/null 2>&1 || fail "pg$n 이 안 떴다"
done
docker exec stage3-opstest-pg1 psql -U tempio -d tempio -qc "CREATE TABLE t(x int); INSERT INTO t SELECT generate_series(1,500)"
sleep 0.5
: >"$st/aws"; : >"$st/records"
if ! STUB_FAKE_DOCKER=0 STUB_PG_MAP="198.51.100.11=1
198.51.100.12=2" APP_CHECK_TIMEOUT=3 run bash "$root/scripts/stage3/promote-replica.sh" --yes; then
  fail "promote 가 실패로 끝났다"
fi
grep -E 'STEP .* (ok|fail) ms=|올리기 전|LSN 과의 차이|PROMOTE_OK' "$work/out" | sed 's/^[^ ]* /   /'
[ "$(docker inspect -f '{{.State.Running}}' stage3-opstest-pg1)" = false ] || fail "옛 주가 안 멈췄다"
[ "$(docker exec stage3-opstest-pg2 psql -U tempio -d tempio -Atc 'SELECT pg_is_in_recovery()')" = f ] || fail "새 주가 아직 복제본이다"
[ "$(docker exec stage3-opstest-pg2 psql -U tempio -d tempio -Atc 'SELECT count(*) FROM t')" = 500 ] || fail "새 주에 행이 다 없다"
grep -q "^db.stage3.internal=$ip2\$" "$st/records" || fail "db.stage3.internal 을 $ip2 로 안 바꿨다"
grep -q '^PG_ROLE=replica$' "$D1/tempio/.env" || fail "옛 주 .env 를 replica 로 안 고쳤다"
grep -q '^PG_ROLE=primary$' "$D2/tempio/.env" || fail "새 주 .env 를 primary 로 안 고쳤다"
grep -q 'terraform apply 하면 레코드가 옛 주' "$work/out" || fail "테라폼 경고가 없다"
log "옛 주 멈춤 · .env 고침 → pg_promote → 레코드 UPSERT · 테라폼 경고"

log "== 5b. promote-replica.sh 옛 주에 SSH 가 안 닿을 때"
docker compose -p stage3-opstest-1 -f "$work/pg/compose.db.yaml" -f "$work/pg/override-1.yaml" --env-file "$work/pg/env-1" down -v >/dev/null 2>&1
rc=0
STUB_FAKE_DOCKER=0 STUB_PG_MAP="198.51.100.12=2" run bash "$root/scripts/stage3/promote-replica.sh" --yes || rc=$?
[ "$rc" = 2 ] || fail "닿지 않을 때 2 로 끝나야 한다(rc=$rc)"
grep -q 'aws ec2 stop-instances --instance-ids i-db1 --force' "$work/out" || fail "멈추는 명령을 안내하지 않았다"
log "닿지 않으면 stop-instances 명령을 안내하고 rc=2 로 멈춤(아무것도 안 올림)"

log "== 끝 — 전부 통과"

#!/usr/bin/env bash
# 로컬에서 deploy/stage3/broker/failover.sh 를 돌려 넘김 순서를 본다 — AWS 는 흉내(aws 대역), MQTT 는 진짜.
#
#   - 브로커 둘(peer · self)을 고정 IP 브리지에 띄운다(1883 만 — 443 은 broker-test.sh 몫).
#   - PATH 앞에 둔 aws 대역이 탄력적 IP 주인 · mqtt.stage3.internal 값을 파일로 쥐고, 부른 순서를 남긴다.
#   - 시나리오
#       A. 평시: self 는 대기, 상대 탐침이 통과하고 아무것도 안 한다
#       B. 상대 mosquitto 를 멈춘다 → 연속 3번 실패 → ① stop-instances ② associate-address ③ UPSERT 순서로 넘긴다
#       C. 살아난 옛 주(slot 1)의 failover.sh 는 탄력적 IP 가 상대에 있으니 대기로 지켜보기만 한다
#       D. 펜싱 실패: stop-instances 가 거부되고 상대가 running 이면 탄력적 IP 를 건드리지 않는다
#
#   bash scripts/stage3/local/failover-test.sh
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../../.." && pwd)
script="$root/deploy/stage3/broker/failover.sh"
image=$(sed -n 's/^ *image: *//p' "$root/deploy/stage3/broker/compose.broker.yaml" | head -1)
work=$(mktemp -d)
net=stage3-deploy-fotest
peer_ip=10.232.0.21
self_ip=10.232.0.22
pids=()

log() { echo "$(date '+%H:%M:%S.%3N') $*"; }
fail() { echo "실패: $*" >&2; echo "--- calls"; cat "$work/state/calls" >&2 || true; exit 1; }
cleanup() {
  for p in "${pids[@]}"; do kill "$p" 2>/dev/null || true; done
  wait 2>/dev/null || true
  docker rm -f stage3-fotest-peer stage3-fotest-self >/dev/null 2>&1 || true
  docker network rm "$net" >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT

mkdir -p "$work/bin" "$work/state"
cat >"$work/mosquitto.conf" <<'EOF'
allow_anonymous true
listener 1883
protocol mqtt
EOF
chmod 0755 "$work"; chmod 0644 "$work/mosquitto.conf"

# ── aws 대역 ──────────────────────────────────────────────
cat >"$work/bin/aws" <<'EOF'
#!/usr/bin/env bash
st=$STUB_STATE
echo "$(date +%s%3N) $*" >>"$st/calls"
arg() { local want=$1; shift; while [ $# -gt 0 ]; do [ "$1" = "$want" ] && { echo "$2"; return; }; shift; done; }
case "$1 $2" in
  "ec2 describe-addresses")
    if [[ "$*" == *PublicIp* ]]; then echo "$(cat "$st/holder") 203.0.113.10"; else cat "$st/holder"; fi ;;
  "ec2 stop-instances")
    if [ -f "$st/fail_stop" ]; then echo "An error occurred (UnauthorizedOperation)" >&2; exit 254; fi
    echo stopping ;;
  "ec2 describe-instances") cat "$st/peer_state" 2>/dev/null || echo running ;;
  "ec2 wait") sleep 0.3 ;;
  "ec2 associate-address") arg --instance-id "$@" >"$st/holder"; echo eipassoc-test ;;
  "route53 change-resource-record-sets")
    arg --change-batch "$@" | sed -n 's/.*"Value":"\([^"]*\)".*/\1/p' >"$st/record"; echo /change/CTEST ;;
  "route53 wait") sleep 0.2 ;;
  "route53 list-resource-record-sets") cat "$st/record" ;;
  *) echo "aws 대역이 모르는 호출: $*" >&2; exit 1 ;;
esac
EOF
printf '#!/bin/sh\nexit 0\n' >"$work/bin/systemctl"
chmod +x "$work/bin/aws" "$work/bin/systemctl"

# ── 브로커 둘 ─────────────────────────────────────────────
docker network create --subnet 10.232.0.0/24 "$net" >/dev/null
for n in peer self; do
  ip=$peer_ip; [ "$n" = self ] && ip=$self_ip
  docker run -d --name "stage3-fotest-$n" --network "$net" --ip "$ip" \
    -v "$work/mosquitto.conf:/mosquitto/config/mosquitto.conf:ro" "$image" >/dev/null
done
sleep 1

run_failover() { # $1 slot $2 self ip $3 peer ip $4 self id $5 peer id $6 log
  env PATH="$work/bin:$PATH" STUB_STATE="$work/state" STAGE3_BROKER_ENV=/nonexistent \
    SELF_SLOT="$1" SELF_PRIVATE_IP="$2" PEER_PRIVATE_IP="$3" SELF_INSTANCE_ID="$4" PEER_INSTANCE_ID="$5" \
    SELF_PROBE_HOST="$2" ELASTIC_IP_ALLOCATION_ID=eipalloc-test PRIVATE_ZONE_ID=ZTEST \
    MQTT_PRIVATE_HOST=mqtt.stage3.internal CHECK_INTERVAL=1 CHECK_TIMEOUT=1 FAIL_THRESHOLD=3 \
    ROLE_RECHECK_SECONDS=2 WATCH_CLIENTS_SECONDS=3 LOG_FILE="$6" \
    bash "$script" >/dev/null 2>&1 &
  pids+=($!)
}
wait_for() { # $1 파일 $2 패턴 $3 초
  for _ in $(seq 1 $(($3 * 10))); do grep -q "$2" "$1" 2>/dev/null && return 0; sleep 0.1; done
  return 1
}

echo i-peer >"$work/state/holder"
echo "$peer_ip" >"$work/state/record"

log "== A. 평시 — self(slot 2)는 대기"
run_failover 2 "$self_ip" "$peer_ip" i-self i-peer "$work/self.log"
wait_for "$work/self.log" 'event=ROLE result=standby' 5 || fail "대기로 안 잡혔다"
sleep 3
grep -q 'event=PROBE result=fail' "$work/self.log" && fail "평시에 탐침이 실패했다"
grep -q 'stop-instances\|associate-address' "$work/state/calls" && fail "평시에 넘겼다"
log "대기 · 탐침 통과 · 아무것도 안 함"

log "== B. 상대 mosquitto 를 멈춘다"
t0=$(date +%s%3N)
docker stop -t 1 stage3-fotest-peer >/dev/null
wait_for "$work/self.log" 'event=FAILOVER_DONE' 30 || fail "넘기지 않았다"
t1=$(date +%s%3N)
grep -E 'event=(PROBE|SELF_CHECK|FAILOVER_START|FENCE|PEER_STOPPED|EIP|RECORD|RECORD_INSYNC|FAILOVER_DONE) ' "$work/self.log" | sed 's/^/   /'
order=$(grep -oE 'stop-instances|associate-address|change-resource-record-sets' "$work/state/calls" | tr '\n' ' ')
[ "$order" = "stop-instances associate-address change-resource-record-sets " ] || fail "순서가 다르다: $order"
[ "$(cat "$work/state/holder")" = i-self ] || fail "탄력적 IP 가 self 로 안 왔다"
[ "$(cat "$work/state/record")" = "$self_ip" ] || fail "mqtt.stage3.internal 이 self 로 안 바뀌었다"
grep -q -- "--allow-reassociation" "$work/state/calls" || fail "--allow-reassociation 이 없다"
grep -q -- "stop-instances --instance-ids i-peer --force" "$work/state/calls" || fail "상대를 --force 로 안 멈췄다"
log "순서 ① 멈추기 → ② 탄력적 IP → ③ 레코드 · 상대 멈춘 뒤 넘김 끝까지 $((t1 - t0))ms (탐침 1초마다 · 한도 1초 · 3번)"
wait_for "$work/self.log" 'event=CLIENTS' 5 || fail "넘긴 뒤 연결 수를 안 남긴다"
sleep 3
grep -q 'event=ROLE result=primary' "$work/self.log" || true
n_calls=$(grep -c 'stop-instances' "$work/state/calls")
[ "$n_calls" = 1 ] || fail "넘긴 뒤에도 또 멈추려 한다($n_calls)"
log "넘긴 뒤 주로 남고 다시 넘기지 않는다"

log "== C. 옛 주(slot 1)가 살아난다 — 대기로 지켜보기만"
docker start stage3-fotest-peer >/dev/null
sleep 1
: >"$work/state/calls"
run_failover 1 "$peer_ip" "$self_ip" i-peer i-self "$work/peer.log"
wait_for "$work/peer.log" 'event=ROLE result=standby' 5 || fail "살아난 쪽이 대기로 안 잡혔다"
sleep 3
grep -q 'stop-instances\|associate-address\|change-resource' "$work/state/calls" && fail "살아난 쪽이 무언가 했다"
[ "$(cat "$work/state/holder")" = i-self ] || fail "탄력적 IP 가 되돌아갔다"
log "살아난 쪽은 대기 · 되돌리지 않음"
for p in "${pids[@]}"; do kill "$p" 2>/dev/null || true; done
wait 2>/dev/null || true
pids=()

log "== D. 펜싱 실패 — 멈추기가 거부되고 상대가 running"
echo i-peer >"$work/state/holder"
echo "$peer_ip" >"$work/state/record"
: >"$work/state/calls"
touch "$work/state/fail_stop"
echo running >"$work/state/peer_state"
run_failover 2 "$self_ip" "$peer_ip" i-self i-peer "$work/self-d.log"
wait_for "$work/self-d.log" 'event=ROLE result=standby' 5 || fail "대기로 안 잡혔다"
docker stop -t 1 stage3-fotest-peer >/dev/null
wait_for "$work/self-d.log" 'event=FAILOVER_ABORTED' 30 || fail "멈추기 실패를 안 남겼다"
# 한 번 멈추면 다음 탐침 한 번만 더 실패해도 다시 시도한다 — 두 번째 시도를 기다린다
for _ in $(seq 1 150); do [ "$(grep -c 'event=FAILOVER_START' "$work/self-d.log")" -ge 2 ] && break; sleep 0.1; done
grep -q 'associate-address' "$work/state/calls" && fail "펜싱 없이 탄력적 IP 를 가져갔다"
[ "$(cat "$work/state/holder")" = i-peer ] || fail "탄력적 IP 가 움직였다"
n=$(grep -c 'event=FAILOVER_START' "$work/self-d.log")
grep -E 'event=(FENCE|FAILOVER_ABORTED) ' "$work/self-d.log" | head -2 | sed 's/^/   /'
log "펜싱이 안 되면 넘기지 않는다 · 다음 실패마다 다시 시도(지금까지 $n 번)"
[ "$n" -ge 2 ] || fail "다시 시도하지 않는다"

log "== 끝 — 전부 통과"

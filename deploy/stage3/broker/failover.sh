#!/usr/bin/env bash
# 3단계 브로커 넘김 — 브로커 EC2 두 대에서 systemd(stage3-failover.service)로 상시 돈다.
#
# 역할은 탄력적 IP 가 정한다. 쥔 쪽이 주, 아닌 쪽이 대기다. 두 대가 같은 스크립트를 돌리고,
# 대기만 상대를 지켜본다 — 넘긴 뒤 되돌리지 않고, 살아난 쪽이 이 규칙대로 대기가 되어 지켜본다.
#
# 대기:
#   CHECK_INTERVAL(5)초마다 상대 사설 IP 1883 에 MQTT 로 붙어 $SYS/broker/uptime 한 통을 받아 본다
#   (CHECK_TIMEOUT 3초). 연달아 FAIL_THRESHOLD(3)번 못 받으면 넘긴다:
#     ① 상대 브로커 EC2 를 멈춘다(stop-instances --force) — 펜싱. 길만 끊긴 경우 수신 · 발송 모듈이 옛 주에
#        붙은 채 남지 않게, 그리고 둘이 동시에 주가 되지 않게. 멈추기를 못 하면 넘기지 않는다.
#     ② 탄력적 IP 를 자기에게 붙인다(associate-address --allow-reassociation) — 허브 길.
#     ③ mqtt.stage3.internal 레코드를 자기 사설 IP 로 바꾼다(TTL 10초) — 앱 · 람다 길.
#   넘기기 전에 자기 브로커가 대답하는지 본다. 자기도 죽어 있으면 넘기지 않는다(죽은 곳으로 넘기는 셈이다).
# 주:
#   ROLE_RECHECK_SECONDS(30)마다 탄력적 IP 와 mqtt.stage3.internal 이 자기를 가리키는지 보고,
#   레코드가 어긋나 있으면(③ 실패 · 손으로 바꿈) 자기 쪽으로 다시 맞춘다.
#
# 측정에 쓰려고 단계마다 시각 · 성공/실패 · 걸린 ms 를 남긴다 — 표준 출력(journalctl -u stage3-failover)과
# LOG_FILE(/var/log/stage3-failover.log) 둘 다. 한 줄 모양:
#   2026-11-08T03:12:01.123+0900 slot=2 event=FENCE result=ok ms=412 detail=…
#
# 환경(/etc/stage3/broker.env, 이름은 테라폼 출력 stage3.brokers[자리] · stage3.* 를 따른다):
#   SELF_SLOT · SELF_INSTANCE_ID · SELF_PRIVATE_IP · PEER_INSTANCE_ID · PEER_PRIVATE_IP ·
#   ELASTIC_IP_ALLOCATION_ID · PRIVATE_ZONE_ID · MQTT_PRIVATE_HOST · AWS_REGION
#
# 손으로 한 번만 재 보기: failover.sh probe   (상대 · 자기 탐침 결과와 역할을 보이고 끝난다)
set -uo pipefail

env_file=${STAGE3_BROKER_ENV:-/etc/stage3/broker.env}
if [ -f "$env_file" ]; then
  set -a
  # shellcheck disable=SC1090
  . "$env_file"
  set +a
fi
: "${SELF_SLOT:?}"
: "${SELF_INSTANCE_ID:?}"
: "${SELF_PRIVATE_IP:?}"
: "${PEER_INSTANCE_ID:?}"
: "${PEER_PRIVATE_IP:?}"
: "${ELASTIC_IP_ALLOCATION_ID:?}"
: "${PRIVATE_ZONE_ID:?}"
: "${MQTT_PRIVATE_HOST:?}"
export AWS_DEFAULT_REGION=${AWS_REGION:-ap-northeast-2}
CHECK_INTERVAL=${CHECK_INTERVAL:-5}
CHECK_TIMEOUT=${CHECK_TIMEOUT:-3}
FAIL_THRESHOLD=${FAIL_THRESHOLD:-3}
ROLE_RECHECK_SECONDS=${ROLE_RECHECK_SECONDS:-30}
# 켜진 뒤 이 시간 동안은 탐침이 실패해도 세지 않는다. 기동 직후에는 네트워크 · 상대 쪽이 덜 준비돼 탐침이 연달아
# 실패할 수 있고, 그대로 세면 살아 있는 주를 펜싱한다(11/08 브로커 1을 켜자마자 그렇게 넘겼다)
STARTUP_GRACE_SECONDS=${STARTUP_GRACE_SECONDS:-60}
RECORD_TTL=${RECORD_TTL:-10}
AWS_RETRIES=${AWS_RETRIES:-3}
# 넘긴 뒤 이 시간 동안 5초마다 자기 브로커의 연결 수를 남긴다(허브 · 수신 재접속 측정)
WATCH_CLIENTS_SECONDS=${WATCH_CLIENTS_SECONDS:-180}
LOG_FILE=${LOG_FILE:-/var/log/stage3-failover.log}
# 자기 브로커를 재는 주소(호스트 네트워크라 127.0.0.1). 로컬 시험이 컨테이너 주소로 바꾼다
SELF_PROBE_HOST=${SELF_PROBE_HOST:-127.0.0.1}

now_ms() { date +%s%3N; }
# event · result · ms · detail
emit() {
  local line
  line="$(date '+%Y-%m-%dT%H:%M:%S.%3N%z') slot=$SELF_SLOT event=$1 result=$2 ms=${3:--} detail=${4:-}"
  echo "$line"
  echo "$line" >>"$LOG_FILE" 2>/dev/null || true
}

# MQTT 로 붙어 QoS1 로 한 통 발행하고 PUBACK 을 받는다. 브로커가 살아 메시지를 처리하는지까지 본다
# (포트만 열린 것과 다르다). 브로커 종류에 묶인 $SYS 토픽을 쓰지 않는다 — mosquitto · EMQX 어느 쪽이든 같다.
# 붙기 · 발행 · PUBACK 을 합쳐 CHECK_TIMEOUT 안에 끝나야 한다 — 상대 기계가 꺼져 있으면 TCP 연결이 응답 없이
# 매달리므로 바깥 timeout 이 끊는다.
probe() { # $1 주소
  timeout "$CHECK_TIMEOUT" mosquitto_pub -h "$1" -p 1883 -i "stage3-probe-$SELF_SLOT-$$" \
    -t "stage3/probe/$SELF_SLOT" -m "$(date +%s)" -q 1 >/dev/null 2>&1
}

aws_retry() { # 명령 … — AWS_RETRIES 번까지, 출력은 표준 출력
  local i out
  for i in $(seq 1 "$AWS_RETRIES"); do
    if out=$(aws "$@" 2>&1); then
      printf '%s' "$out"
      return 0
    fi
    [ "$i" -lt "$AWS_RETRIES" ] && sleep 1
  done
  printf '%s' "$out"
  return 1
}

eip_holder() {
  aws ec2 describe-addresses --allocation-ids "$ELASTIC_IP_ALLOCATION_ID" \
    --query 'Addresses[0].InstanceId' --output text 2>/dev/null
}

record_value() {
  aws route53 list-resource-record-sets --hosted-zone-id "$PRIVATE_ZONE_ID" \
    --start-record-name "$MQTT_PRIVATE_HOST" --start-record-type A --max-items 1 \
    --query "ResourceRecordSets[?Name=='${MQTT_PRIVATE_HOST%.}.'].ResourceRecords[0].Value | [0]" --output text 2>/dev/null
}

# ③ — mqtt.stage3.internal 을 자기 사설 IP 로. 바꾸기를 보내고 퍼질 때까지(INSYNC) 기다린다
point_record_here() {
  local t change id
  t=$(now_ms)
  change=$(printf '{"Comment":"stage3 failover slot %s","Changes":[{"Action":"UPSERT","ResourceRecordSet":{"Name":"%s","Type":"A","TTL":%s,"ResourceRecords":[{"Value":"%s"}]}}]}' \
    "$SELF_SLOT" "$MQTT_PRIVATE_HOST" "$RECORD_TTL" "$SELF_PRIVATE_IP")
  if ! id=$(aws_retry route53 change-resource-record-sets --hosted-zone-id "$PRIVATE_ZONE_ID" \
    --change-batch "$change" --query 'ChangeInfo.Id' --output text); then
    emit RECORD fail "$(($(now_ms) - t))" "$(echo "$id" | tr '\n' ' ' | cut -c1-200)"
    return 1
  fi
  emit RECORD ok "$(($(now_ms) - t))" "$MQTT_PRIVATE_HOST=$SELF_PRIVATE_IP change=$id"
  t=$(now_ms)
  if aws route53 wait resource-record-sets-changed --id "$id" 2>/dev/null; then
    emit RECORD_INSYNC ok "$(($(now_ms) - t))" "$id"
  else
    emit RECORD_INSYNC fail "$(($(now_ms) - t))" "$id"
  fi
}

# 넘긴 뒤 자기 브로커의 연결 수를 남긴다 — 허브 · 수신이 다시 붙는 모양을 잰다
watch_clients() {
  local start end n
  start=$(now_ms)
  end=$((start + WATCH_CLIENTS_SECONDS * 1000))
  while [ "$(now_ms)" -lt "$end" ]; do
    # 허브는 WSS 443 으로 붙는다. 브로커 종류에 묶이지 않게 443 의 TCP 연결 수를 센다
    n=$(ss -Htn state established "( sport = :443 )" 2>/dev/null | wc -l || echo "?")
    emit CLIENTS ok "$(($(now_ms) - start))" "connected=$n"
    sleep 5
  done
}

failover() {
  local t0 t out state=
  t0=$(now_ms)
  emit FAILOVER_START ok 0 "peer=$PEER_INSTANCE_ID($PEER_PRIVATE_IP) fails=$fails"

  # ① 펜싱 — 상대를 멈춘다. --force: 정상 종료를 기다리지 않는다(전원을 뽑는 것과 같다)
  t=$(now_ms)
  if out=$(aws_retry ec2 stop-instances --instance-ids "$PEER_INSTANCE_ID" --force \
    --query 'StoppingInstances[0].CurrentState.Name' --output text); then
    state=$out
  else
    # 이미 지워진(terminated) 인스턴스는 멈추기가 거부된다 — 그 상태면 멈춘 것과 같다
    state=$(aws ec2 describe-instances --instance-ids "$PEER_INSTANCE_ID" \
      --query 'Reservations[0].Instances[0].State.Name' --output text 2>/dev/null || echo unknown)
    case "$state" in
      stopping | stopped | shutting-down | terminated) ;;
      *)
        emit FENCE fail "$(($(now_ms) - t))" "peer_state=$state $(echo "$out" | tr '\n' ' ' | cut -c1-200)"
        emit FAILOVER_ABORTED fail "$(($(now_ms) - t0))" "상대를 멈추지 못해 넘기지 않는다 — 다음 탐침 실패 때 다시 한다"
        return 1
        ;;
    esac
  fi
  emit FENCE ok "$(($(now_ms) - t))" "peer_state=$state"
  # 실제로 멈추기까지 걸린 시간은 따로 잰다(넘김을 기다리게 하지 않는다)
  (
    ts=$(now_ms)
    if aws ec2 wait instance-stopped --instance-ids "$PEER_INSTANCE_ID" 2>/dev/null; then
      emit PEER_STOPPED ok "$(($(now_ms) - ts))" "$PEER_INSTANCE_ID"
    else
      emit PEER_STOPPED fail "$(($(now_ms) - ts))" "$PEER_INSTANCE_ID"
    fi
  ) &

  # ② 탄력적 IP
  t=$(now_ms)
  if ! out=$(aws_retry ec2 associate-address --allocation-id "$ELASTIC_IP_ALLOCATION_ID" \
    --instance-id "$SELF_INSTANCE_ID" --allow-reassociation --query 'AssociationId' --output text); then
    emit EIP fail "$(($(now_ms) - t))" "$(echo "$out" | tr '\n' ' ' | cut -c1-200)"
    emit FAILOVER_ABORTED fail "$(($(now_ms) - t0))" "상대는 멈췄다 — 다음 탐침 실패 때 탄력적 IP 를 다시 가져온다"
    return 1
  fi
  emit EIP ok "$(($(now_ms) - t))" "association=$out"
  role=primary

  # ③ 사설 레코드. 실패해도 주로 남는다 — 주의 확인 바퀴가 다시 맞춘다
  point_record_here || true

  emit FAILOVER_DONE ok "$(($(now_ms) - t0))" "이제 이 브로커(slot $SELF_SLOT)가 주다. 되돌리지 않는다"
  # 대기 몫이던 인증서를 주 몫으로 — S3 사본을 이미 갖고 있으니 바로 끝난다. 곧 끝날 것이면 여기서 받는다
  systemctl start --no-block stage3-cert-sync.service 2>/dev/null || true
  watch_clients &
  return 0
}

refresh_role() {
  local holder
  if ! holder=$(eip_holder) || [ -z "$holder" ]; then
    emit ROLE_CHECK fail - "describe-addresses 실패 — 역할을 $role 로 둔다"
    return
  fi
  local new
  if [ "$holder" = "$SELF_INSTANCE_ID" ]; then
    new=primary
  elif [ "$holder" = "$PEER_INSTANCE_ID" ]; then
    new=standby
  else
    # 아무 데도 안 붙었거나 다른 곳 — 사람이 볼 일. 건강한 상대를 멈추지 않도록 지켜보기만 한다
    new=standby
    emit ROLE_CHECK warn - "탄력적 IP 가 $holder 에 붙어 있다(나도 상대도 아님)"
  fi
  if [ "$new" != "$role" ]; then
    emit ROLE "$new" - "탄력적 IP holder=$holder"
    role=$new
    fails=0
  fi
  if [ "$role" = primary ]; then
    local rec
    rec=$(record_value || true)
    if [ "$rec" != "$SELF_PRIVATE_IP" ]; then
      emit RECORD_DRIFT warn - "$MQTT_PRIVATE_HOST=$rec — 자기 쪽($SELF_PRIVATE_IP)으로 맞춘다"
      point_record_here || true
    fi
  fi
}

if [ "${1:-}" = probe ]; then
  role=unknown
  fails=0
  refresh_role
  for target in "$PEER_PRIVATE_IP" "$SELF_PROBE_HOST"; do
    t=$(now_ms)
    if probe "$target"; then r=ok; else r=fail; fi
    emit PROBE "$r" "$(($(now_ms) - t))" "target=$target"
  done
  echo "역할: $role"
  exit 0
fi

role=unknown
fails=0
last_role_check=0
started_s=$(date +%s)
emit START ok - "interval=${CHECK_INTERVAL}s timeout=${CHECK_TIMEOUT}s threshold=$FAIL_THRESHOLD grace=${STARTUP_GRACE_SECONDS}s peer=$PEER_INSTANCE_ID($PEER_PRIVATE_IP)"
trap 'emit STOP ok - "signal"; exit 0' TERM INT

while :; do
  tick=$(now_ms)
  if [ "$role" = unknown ] || [ $(( $(date +%s) - last_role_check )) -ge "$ROLE_RECHECK_SECONDS" ]; then
    refresh_role
    last_role_check=$(date +%s)
  fi

  if [ "$role" = standby ]; then
    t=$(now_ms)
    if probe "$PEER_PRIVATE_IP"; then
      [ "$fails" -gt 0 ] && emit PROBE ok "$(($(now_ms) - t))" "회복 — 연속 실패 $fails 에서 0 으로"
      fails=0
    elif [ $(( $(date +%s) - started_s )) -lt "$STARTUP_GRACE_SECONDS" ]; then
      emit PROBE fail "$(($(now_ms) - t))" "기동 직후 유예 — 세지 않는다"
    else
      fails=$((fails + 1))
      emit PROBE fail "$(($(now_ms) - t))" "연속 $fails/$FAIL_THRESHOLD"
      if [ "$fails" -ge "$FAIL_THRESHOLD" ]; then
        # 넘기기 직전에 다시 본다 — 그새 누가 넘겼거나(사람) 내가 이미 주일 수 있다
        refresh_role
        last_role_check=$(date +%s)
        if [ "$role" = standby ]; then
          t=$(now_ms)
          if probe "$SELF_PROBE_HOST"; then
            emit SELF_CHECK ok "$(($(now_ms) - t))" "자기 브로커가 대답한다"
            # 넘기다 멈췄으면(펜싱 · 탄력적 IP 실패) 다음 탐침 한 번만 더 실패해도 다시 한다
            if failover; then fails=0; else fails=$((FAIL_THRESHOLD - 1)); fi
          else
            emit SELF_CHECK fail "$(($(now_ms) - t))" "자기 브로커도 대답하지 않는다 — 넘기지 않는다"
            fails=0
          fi
        else
          fails=0
        fi
      fi
    fi
  fi
  # 탐침 시간을 빼고 기다린다 — 실패한 탐침이 CHECK_TIMEOUT 을 다 써도 CHECK_INTERVAL 마다 한 번이 되게
  rest=$((CHECK_INTERVAL * 1000 - ($(now_ms) - tick)))
  if [ "$rest" -gt 0 ]; then sleep "$(printf '%d.%03d' $((rest / 1000)) $((rest % 1000)))"; fi
done

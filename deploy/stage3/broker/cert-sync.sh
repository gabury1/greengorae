#!/usr/bin/env bash
# 3단계 브로커 인증서 받기 · 갱신 · 나누기 — 브로커 EC2 두 대에서 systemd 타이머(stage3-cert-sync.timer)로 돈다.
#
#   cert-sync.sh run      한 바퀴(타이머가 부른다)
#   cert-sync.sh status   지금 가진 인증서 · S3 사본 · 역할을 보인다
#
# 역할은 탄력적 IP 가 정한다. 탄력적 IP 를 쥔 쪽(주)만 Let's Encrypt 에서 받는다 — 공개 이름
# mqtt-stage3.greengorae.com 이 그 IP 를 가리켜 HTTP-01 검증이 주에게만 온다(보안 그룹 broker-80-any 가
# 「acme http-01」로 80 을 연다). 대기는 S3 사본만 내려받는다. 같은 이름 인증서는 주 5장까지라 둘이 따로 받지 않는다.
#
# 한 바퀴:
#   1. S3 사본이 지금 것보다 늦게 끝나면(넘김 직후 · 대기) 그것으로 갈아 넣는다.
#   2. 주이고, 인증서가 없거나 RENEW_BEFORE_DAYS 안에 끝나면 certbot(standalone, 80)으로 받는다.
#      키는 ECDSA P-256, 사슬은 ISRG Root X1 쪽을 고른다(--preferred-chain). 허브가 X1 · ECDSA 만 믿는다.
#   3. 주는 지금 것이 S3 사본보다 늦게 끝나면 S3 에 올린다.
#   4. 바뀌었으면 mosquitto 에 SIGHUP. 443 이 새 인증서를 내는지 확인하고, 아니면 컨테이너를 다시 시작한다.
#      (eclipse-mosquitto 2.1.2 에서 SIGHUP 으로 웹소켓 리스너 인증서가 바뀌는 것을 확인했다 — scripts/stage3/local/broker-test.sh)
#
# ACME 계정은 S3 에 맡기지 않는다. 넘김 뒤 새 주가 처음 받을 때 그 기계에서 계정을 새로 만든다.
#
# 환경(/etc/stage3/broker.env): MQTT_PUBLIC_HOST · BROKER_TLS_BUCKET · ELASTIC_IP_ALLOCATION_ID · SELF_INSTANCE_ID ·
#   AWS_REGION · ACME_EMAIL(빈 값이면 메일 없이) · ACME_SERVER(기본 운영 디렉터리)
set -euo pipefail

env_file=${STAGE3_BROKER_ENV:-/etc/stage3/broker.env}
if [ -f "$env_file" ]; then
  set -a
  # shellcheck disable=SC1090
  . "$env_file"
  set +a
fi
: "${MQTT_PUBLIC_HOST:?}"
: "${BROKER_TLS_BUCKET:?}"
: "${ELASTIC_IP_ALLOCATION_ID:?}"
: "${SELF_INSTANCE_ID:?}"
export AWS_DEFAULT_REGION=${AWS_REGION:-ap-northeast-2}
DEPLOY_DIR=${DEPLOY_DIR:-/home/ubuntu/tempio}
CERT_DIR=${CERT_DIR:-$DEPLOY_DIR/certs}
LE_DIR=${LE_DIR:-/var/lib/stage3-letsencrypt}
CERTBOT_IMAGE=${CERTBOT_IMAGE:-certbot/certbot:v5.9.0}
ACME_SERVER=${ACME_SERVER:-https://acme-v02.api.letsencrypt.org/directory}
ACME_EMAIL=${ACME_EMAIL:-}
RENEW_BEFORE_DAYS=${RENEW_BEFORE_DAYS:-30}
MOSQUITTO_CONTAINER=${MOSQUITTO_CONTAINER:-stage3-mosquitto}
MOSQUITTO_UID=${MOSQUITTO_UID:-1883} # eclipse-mosquitto 이미지의 mosquitto 사용자 — SIGHUP 때 이 사용자로 다시 읽는다

# 발급자 폴더 — 스테이징 인증서가 운영 인증서 자리를 덮지 않게 S3 키에 넣는다(부하시험 caddy-cert-sync 와 같은 짓기)
issuer_key=$(printf '%s' "${ACME_SERVER#https://}" | tr '/' '-')
s3_url="s3://$BROKER_TLS_BUCKET/tls/$issuer_key/$MQTT_PUBLIC_HOST.tgz"

log() { echo "$(date '+%Y-%m-%dT%H:%M:%S.%3N%z') [cert-sync] $*"; }

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

# 인증서와 키가 짝인지 — 쓰는 도중에 묶으면 한쪽만 새것일 수 있다
pair_ok() { # $1 폴더(fullchain.pem · privkey.pem)
  [ -s "$1/fullchain.pem" ] && [ -s "$1/privkey.pem" ] || return 1
  local a b
  a=$(openssl x509 -in "$1/fullchain.pem" -noout -pubkey 2>/dev/null | sha256sum) || return 1
  b=$(openssl pkey -in "$1/privkey.pem" -pubout 2>/dev/null | sha256sum) || return 1
  [ "$a" = "$b" ]
}
not_after() { date -d "$(openssl x509 -in "$1" -noout -enddate | cut -d= -f2)" +%s; }
fingerprint() { openssl x509 -in "$1" -noout -fingerprint -sha256 | cut -d= -f2; }
describe() { # $1 fullchain.pem
  echo "$(openssl x509 -in "$1" -noout -enddate | cut -d= -f2) · $(fingerprint "$1" | cut -c1-17)…"
}

# 허브가 받을 수 있는 인증서인가 — 받지 못할 것이면 크게 남긴다(갈아 넣는 것은 막지 않는다: 없는 것보다 낫다)
check_for_hub() { # $1 fullchain.pem
  local top
  openssl x509 -in "$1" -noout -checkhost "$MQTT_PUBLIC_HOST" | grep -q 'does match' ||
    log "CHAIN_WARN 인증서 이름이 $MQTT_PUBLIC_HOST 와 맞지 않는다"
  openssl x509 -in "$1" -noout -text | grep -q 'ASN1 OID: prime256v1' ||
    log "CHAIN_WARN 끝 인증서 키가 ECDSA P-256 이 아니다 — 허브가 못 붙는다"
  top=$(openssl crl2pkcs7 -nocrl -certfile "$1" | openssl pkcs7 -print_certs -noout | grep '^issuer' | tail -1 || true)
  case "$top" in
    *"ISRG Root X1"*) ;;
    *) log "CHAIN_WARN 사슬 맨 위 발급자가 ISRG Root X1 이 아니다($top) — 허브가 못 붙는다. ACME 사슬 정책을 확인하라" ;;
  esac
}

# 폴더의 짝을 mosquitto 가 읽는 자리에 넣는다. 같으면 아무것도 안 하고 1 을 돌려준다
install_pair() { # $1 폴더
  install -d -m 0755 "$CERT_DIR"
  if pair_ok "$CERT_DIR" && cmp -s "$1/fullchain.pem" "$CERT_DIR/fullchain.pem" && cmp -s "$1/privkey.pem" "$CERT_DIR/privkey.pem"; then
    return 1
  fi
  install -m 0644 -o "$MOSQUITTO_UID" -g "$MOSQUITTO_UID" "$1/fullchain.pem" "$CERT_DIR/.fullchain.pem.new"
  install -m 0600 -o "$MOSQUITTO_UID" -g "$MOSQUITTO_UID" "$1/privkey.pem" "$CERT_DIR/.privkey.pem.new"
  mv -f "$CERT_DIR/.privkey.pem.new" "$CERT_DIR/privkey.pem"
  mv -f "$CERT_DIR/.fullchain.pem.new" "$CERT_DIR/fullchain.pem"
  return 0
}

fetch_s3() { # → $tmp/s3 에 풀고 짝이 맞으면 0
  rm -rf "$tmp/s3" "$tmp/s3.tgz"
  # 키가 없으면 목록 권한이 있어도 404, 없으면 403 — 둘 다 「맡긴 것 없음」으로 본다
  aws s3 cp --only-show-errors "$s3_url" "$tmp/s3.tgz" 2>/dev/null || return 1
  install -d -m 0700 "$tmp/s3"
  tar -xzf "$tmp/s3.tgz" -C "$tmp/s3" fullchain.pem privkey.pem 2>/dev/null || return 1
  pair_ok "$tmp/s3"
}

put_s3() {
  tar -czf "$tmp/up.tgz" -C "$CERT_DIR" fullchain.pem privkey.pem
  aws s3 cp --only-show-errors "$tmp/up.tgz" "$s3_url"
  log "S3 에 맡겼다: $(describe "$CERT_DIR/fullchain.pem") → $s3_url"
}

# 역할 — 탄력적 IP 를 쥔 인스턴스 · 그 공인 IP. 못 읽으면 unknown(받지 않고 내려받기만 한다)
read_role() {
  local out
  if out=$(aws ec2 describe-addresses --allocation-ids "$ELASTIC_IP_ALLOCATION_ID" \
    --query 'Addresses[0].[InstanceId,PublicIp]' --output text 2>/dev/null); then
    eip_holder=$(echo "$out" | awk '{print $1}')
    eip_public=$(echo "$out" | awk '{print $2}')
    if [ "$eip_holder" = "$SELF_INSTANCE_ID" ]; then role=primary; else role=standby; fi
  else
    role=unknown eip_holder=- eip_public=-
  fi
}

issue() { # certbot standalone 으로 받아 $tmp/new 에 둔다
  local resolved
  # 공개 이름이 탄력적 IP 를 안 가리키면 검증이 실패한다 — 실패도 시간당 5번 한도에 든다. 먼저 본다
  resolved=$(getent ahostsv4 "$MQTT_PUBLIC_HOST" | awk 'NR==1{print $1}' || true)
  if [ "$resolved" != "$eip_public" ]; then
    log "ISSUE_SKIPPED $MQTT_PUBLIC_HOST 가 $resolved 를 가리킨다(탄력적 IP $eip_public 가 아니다)"
    return 1
  fi
  local email_args=(--register-unsafely-without-email)
  [ -n "$ACME_EMAIL" ] && email_args=(--email "$ACME_EMAIL")
  install -d -m 0700 "$LE_DIR"
  log "ISSUE_START $MQTT_PUBLIC_HOST ($ACME_SERVER)"
  # --force-renewal: 받을지는 위에서 이미 정했다. 이 기계에 예전 기록이 남아 있어도 새로 받는다
  if ! docker run --rm --name stage3-certbot --network host -v "$LE_DIR:/etc/letsencrypt" "$CERTBOT_IMAGE" \
    certonly --standalone --non-interactive --agree-tos "${email_args[@]}" \
    --server "$ACME_SERVER" -d "$MQTT_PUBLIC_HOST" --cert-name "$MQTT_PUBLIC_HOST" \
    --key-type ecdsa --elliptic-curve secp256r1 --preferred-chain "ISRG Root X1" --force-renewal; then
    log "ISSUE_FAILED"
    return 1
  fi
  install -d -m 0700 "$tmp/new"
  cp -L "$LE_DIR/live/$MQTT_PUBLIC_HOST/fullchain.pem" "$LE_DIR/live/$MQTT_PUBLIC_HOST/privkey.pem" "$tmp/new/"
  pair_ok "$tmp/new" || { log "ISSUE_FAILED 받은 인증서 · 키가 짝이 아니다"; return 1; }
  log "ISSUE_OK $(describe "$tmp/new/fullchain.pem")"
}

served_fingerprint() {
  openssl s_client -connect 127.0.0.1:443 -servername "$MQTT_PUBLIC_HOST" </dev/null 2>/dev/null |
    openssl x509 -noout -fingerprint -sha256 2>/dev/null | cut -d= -f2
}

reload_mosquitto() {
  local running want
  # 없는 컨테이너면 inspect 가 빈 줄을 내고 실패한다 — `|| echo` 를 안에 두면 값이 "\nmissing" 이 된다
  running=$(docker inspect -f '{{.State.Running}}' "$MOSQUITTO_CONTAINER" 2>/dev/null) || running=missing
  case "$running" in
    missing)
      log "mosquitto 컨테이너가 없다 — 다음 compose up 이 새 인증서로 띄운다"
      return 0
      ;;
    false)
      # 인증서가 없어 443 을 못 열고 죽어 있던 경우(대기의 첫 기동 등)
      docker restart "$MOSQUITTO_CONTAINER" >/dev/null
      log "RELOAD 멈춰 있던 mosquitto 를 다시 시작했다"
      return 0
      ;;
  esac
  want=$(fingerprint "$CERT_DIR/fullchain.pem")
  docker kill -s HUP "$MOSQUITTO_CONTAINER" >/dev/null
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    if [ "$(served_fingerprint)" = "$want" ]; then
      log "RELOAD SIGHUP — 443 이 새 인증서를 낸다"
      return 0
    fi
    sleep 0.5
  done
  log "RELOAD SIGHUP 뒤에도 443 이 옛 인증서다 — 컨테이너를 다시 시작한다(연결이 한 번 끊긴다)"
  docker restart "$MOSQUITTO_CONTAINER" >/dev/null
}

run() {
  local changed=0 have=0 s3=0 local_end=0 s3_end=0
  read_role
  pair_ok "$CERT_DIR" && { have=1; local_end=$(not_after "$CERT_DIR/fullchain.pem"); }
  fetch_s3 && { s3=1; s3_end=$(not_after "$tmp/s3/fullchain.pem"); }

  # 1. S3 사본이 더 늦게 끝나면 그것을 쓴다
  if [ "$s3" = 1 ] && { [ "$have" = 0 ] || [ "$s3_end" -gt "$local_end" ]; }; then
    check_for_hub "$tmp/s3/fullchain.pem"
    if install_pair "$tmp/s3"; then
      changed=1 have=1 local_end=$s3_end
      log "S3 사본으로 갈아 넣었다: $(describe "$CERT_DIR/fullchain.pem")"
    fi
  fi

  if [ "$role" = primary ]; then
    # 2. 없거나 곧 끝나면 받는다
    if [ "$have" = 0 ] || ! openssl x509 -in "$CERT_DIR/fullchain.pem" -noout -checkend $((RENEW_BEFORE_DAYS * 86400)) >/dev/null; then
      if issue; then
        check_for_hub "$tmp/new/fullchain.pem"
        install_pair "$tmp/new" && changed=1
        have=1 local_end=$(not_after "$CERT_DIR/fullchain.pem")
      fi
    fi
    # 3. 주가 가진 것이 S3 사본보다 늦게 끝나면 올린다
    if [ "$have" = 1 ] && { [ "$s3" = 0 ] || [ "$local_end" -gt "$s3_end" ]; }; then
      put_s3
    fi
  fi

  # 4. 바뀌었으면 mosquitto 에 알린다
  [ "$changed" = 1 ] && reload_mosquitto
  if [ "$have" = 1 ]; then
    log "역할=$role · 인증서 $(describe "$CERT_DIR/fullchain.pem")$([ "$changed" = 1 ] && echo ' (바뀜)')"
  else
    log "역할=$role · 인증서 없음 — 443 이 열리지 않는다$([ "$role" = standby ] && echo '(주가 S3 에 올리면 다음 바퀴에 받는다)')"
  fi
}

status() {
  read_role
  echo "역할: $role (탄력적 IP $eip_public 를 $eip_holder 가 쥠, 나 $SELF_INSTANCE_ID)"
  if pair_ok "$CERT_DIR"; then echo "가진 것: $(describe "$CERT_DIR/fullchain.pem")"; else echo "가진 것: 없음"; fi
  if fetch_s3; then echo "S3 사본: $(describe "$tmp/s3/fullchain.pem") ($s3_url)"; else echo "S3 사본: 없음 ($s3_url)"; fi
  local served
  served=$(served_fingerprint || true)
  echo "443 이 내는 것: ${served:-응답 없음}"
}

case "${1:-run}" in
  run) run ;;
  status) status ;;
  *) echo "쓰는 법: cert-sync.sh run|status" >&2; exit 2 ;;
esac

#!/usr/bin/env bash
# deploy/stage3/broker/cert-sync.sh 의 판단을 대역(aws · docker · getent)으로 돌려 본다.
# Let's Encrypt 에는 가지 않는다 — certbot 대역이 자체 서명 ECDSA 인증서를 LE 폴더 모양으로 만든다.
# mosquitto 에 SIGHUP 을 보내 인증서가 바뀌는 것은 broker-test.sh 가 진짜 컨테이너로 본다.
#
#   1. 주 · 아무것도 없음        → certbot 으로 받고 · 넣고 · S3 에 올린다
#   2. 대기 · 없음 · S3 에 있음   → S3 사본을 넣는다. certbot 을 부르지 않는다
#   3. 주 · 넉넉히 남음 · S3 같음 → 아무것도 안 한다
#   4. 주 · 10일 남음             → 새로 받고 S3 를 덮는다
#   5. 주 · 공개 이름이 딴 곳     → 받지 않는다(검증 실패도 한도에 든다)
#   6. 넘긴 직후 새 주 · S3 사본이 더 늦게 끝남 → S3 사본을 넣고 받지 않는다
#
#   bash scripts/stage3/local/cert-sync-test.sh
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../../.." && pwd)
script="$root/deploy/stage3/broker/cert-sync.sh"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
host=mqtt-stage3.greengorae.com
eip=203.0.113.10

log() { echo "$(date '+%H:%M:%S.%3N') $*"; }
fail() { echo "실패: $*" >&2; cat "$work/out" >&2 || true; exit 1; }

mkdir -p "$work/bin" "$work/state/s3"
cat >"$work/bin/aws" <<'EOF'
#!/usr/bin/env bash
st=$STUB_STATE
echo "$*" >>"$st/calls"
case "$1 $2" in
  "ec2 describe-addresses") echo "$(cat "$st/holder") 203.0.113.10" ;;
  "s3 cp")
    src=$4 dst=$5
    [ "$3" != --only-show-errors ] && { src=$3 dst=$4; }
    if [[ "$src" == s3://* ]]; then
      f="$st/s3/$(echo "${src#s3://}" | tr '/' '_')"; [ -f "$f" ] || { echo "404" >&2; exit 1; }; cp "$f" "$dst"
    else
      cp "$src" "$st/s3/$(echo "${dst#s3://}" | tr '/' '_')"
    fi ;;
  *) echo "모르는 호출 $*" >&2; exit 1 ;;
esac
EOF
cat >"$work/bin/docker" <<'EOF'
#!/usr/bin/env bash
st=$STUB_STATE
echo "$*" >>"$st/docker"
case "$1" in
  inspect) echo missing ;;
  run)
    le=$(echo "$*" | sed -n 's/.*-v \([^:]*\):\/etc\/letsencrypt.*/\1/p')
    host=$(echo "$*" | sed -n 's/.* -d \([^ ]*\) .*/\1/p')
    mkdir -p "$le/live/$host"
    openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days "${STUB_DAYS:-90}" \
      -subj "/CN=$host" -addext "subjectAltName=DNS:$host" \
      -keyout "$le/live/$host/privkey.pem" -out "$le/live/$host/fullchain.pem" 2>/dev/null ;;
  *) exit 0 ;;
esac
EOF
cat >"$work/bin/getent" <<'EOF'
#!/usr/bin/env bash
echo "${STUB_RESOLVED:-203.0.113.10} STREAM $3"
EOF
chmod +x "$work/bin/"*

make_pair() { # $1 폴더 $2 남은 날
  mkdir -p "$1"
  openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days "$2" \
    -subj "/CN=$host" -addext "subjectAltName=DNS:$host" -keyout "$1/privkey.pem" -out "$1/fullchain.pem" 2>/dev/null
}
s3_obj="$work/state/s3/stage3-greengorae-broker-tls_tls_acme-v02.api.letsencrypt.org-directory_$host.tgz"

run_sync() { # $1 주인(i-self 면 주)
  echo "$1" >"$work/state/holder"
  : >"$work/state/docker"; : >"$work/state/calls"
  env PATH="$work/bin:$PATH" STUB_STATE="$work/state" STAGE3_BROKER_ENV=/nonexistent \
    MQTT_PUBLIC_HOST="$host" BROKER_TLS_BUCKET=stage3-greengorae-broker-tls \
    ELASTIC_IP_ALLOCATION_ID=eipalloc-test SELF_INSTANCE_ID=i-self \
    CERT_DIR="$work/certs" LE_DIR="$work/le" MOSQUITTO_UID="$(id -u)" \
    STUB_RESOLVED="${STUB_RESOLVED:-$eip}" STUB_DAYS="${STUB_DAYS:-90}" \
    bash "$script" run >"$work/out" 2>&1 || fail "cert-sync 가 실패로 끝났다"
}
end_of() { openssl x509 -in "$1" -noout -enddate | cut -d= -f2; }

log "== 1. 주 · 아무것도 없음"
run_sync i-self
grep -q 'certonly' "$work/state/docker" || fail "certbot 을 안 불렀다"
grep -q -- '--key-type ecdsa --elliptic-curve secp256r1 --preferred-chain ISRG Root X1' "$work/state/docker" || fail "certbot 인자가 다르다"
[ -s "$work/certs/privkey.pem" ] || fail "인증서를 안 넣었다"
[ "$(stat -c %a "$work/certs/privkey.pem")" = 600 ] || fail "키 권한이 600 이 아니다"
[ -f "$s3_obj" ] || fail "S3 에 안 올렸다"
grep -q 'CHAIN_WARN 사슬 맨 위 발급자가 ISRG Root X1 이 아니다' "$work/out" || fail "자체 서명 사슬을 경고하지 않았다"
log "받음 · 넣음(키 0600) · S3 올림 · 자체 서명 사슬 경고"

log "== 2. 대기 · 없음 · S3 에 있음"
rm -rf "$work/certs"
run_sync i-peer
grep -q certonly "$work/state/docker" && fail "대기가 certbot 을 불렀다"
cmp -s <(tar -xzOf "$s3_obj" fullchain.pem) "$work/certs/fullchain.pem" || fail "S3 사본과 다르다"
grep -q 's3 cp --only-show-errors /' "$work/state/calls" && fail "대기가 S3 에 올렸다"
log "S3 사본을 넣음 · 받지도 올리지도 않음"

log "== 3. 주 · 넉넉히 남음 · S3 같음"
run_sync i-self
grep -q certonly "$work/state/docker" && fail "받을 때가 아닌데 받았다"
grep -q 's3 cp --only-show-errors /' "$work/state/calls" && fail "같은데 올렸다"
grep -q '(바뀜)' "$work/out" && fail "바뀐 게 없는데 바뀜이라 한다"
log "아무것도 안 함"

log "== 4. 주 · 10일 남음"
make_pair "$work/certs" 10
before=$(end_of "$work/certs/fullchain.pem")
rm -f "$s3_obj"
run_sync i-self
grep -q certonly "$work/state/docker" || fail "곧 끝나는데 안 받았다"
after=$(end_of "$work/certs/fullchain.pem")
[ "$before" != "$after" ] || fail "인증서가 그대로다"
[ -f "$s3_obj" ] || fail "새 인증서를 S3 에 안 올렸다"
log "새로 받음($before → $after) · S3 덮음"

log "== 5. 주 · 공개 이름이 딴 곳"
make_pair "$work/certs" 10
rm -f "$s3_obj"
STUB_RESOLVED=198.51.100.7 run_sync i-self
grep -q certonly "$work/state/docker" && fail "이름이 딴 곳인데 받았다"
grep -q ISSUE_SKIPPED "$work/out" || fail "건너뛴 까닭을 안 남겼다"
log "받지 않음 · ISSUE_SKIPPED"

log "== 6. 넘긴 직후 새 주 · S3 사본이 더 늦게 끝남"
make_pair "$work/s3new" 80
tar -czf "$s3_obj" -C "$work/s3new" fullchain.pem privkey.pem
make_pair "$work/certs" 40
run_sync i-self
grep -q certonly "$work/state/docker" && fail "S3 에 넉넉한 것이 있는데 받았다"
cmp -s "$work/s3new/fullchain.pem" "$work/certs/fullchain.pem" || fail "S3 사본을 안 넣었다"
log "S3 사본을 넣음 · 받지 않음"

log "== 끝 — 전부 통과"

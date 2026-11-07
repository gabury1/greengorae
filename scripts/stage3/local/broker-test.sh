#!/usr/bin/env bash
# 로컬 도커에서 3단계 브로커 설정을 띄워 본다 — Let's Encrypt · 탄력적 IP · Route 53 은 빼고.
#
#   1. deploy/stage3/broker/compose.broker.yaml 과 mosquitto.conf 를 그대로 띄운다. 다른 것은 둘:
#      호스트 네트워크 대신 브리지 + 127.0.0.1 포트(파이의 443 은 Caddy 가 쓴다), 인증서는 자체 서명 ECDSA P-256.
#   2. 443(WSS): TLS 가 ECDSA 인증서로 열리나 · /mqtt 웹소켓 업그레이드(101) · WSS 로 MQTT 발행 → 1883 구독이 받나.
#   3. 1883: 넘김 스크립트가 쓰는 탐침($SYS/broker/uptime 한 통)이 3초 안에 돌아오나.
#   4. 인증서 바꾸기: 새 인증서로 갈아 넣고 SIGHUP 을 보내면 443 이 새 인증서를 내주나(cert-sync.sh 의 reload).
#
#   bash scripts/stage3/local/broker-test.sh
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../../.." && pwd)
work=$(mktemp -d)
image=$(sed -n 's/^ *image: *//p' "$root/deploy/stage3/broker/compose.broker.yaml" | head -1)
host=mqtt-stage3.greengorae.com
wss_port=18443
mqtt_port=11883
project=stage3-deploy-brokertest

log() { echo "$(date '+%H:%M:%S.%3N') $*"; }
fail() { echo "실패: $*" >&2; docker logs stage3-mosquitto 2>&1 | tail -20 >&2; exit 1; }
compose() { docker compose -p "$project" -f "$work/compose.broker.yaml" -f "$work/override.yaml" "$@"; }
cleanup() {
  compose down -v >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT

cp "$root/deploy/stage3/broker/compose.broker.yaml" "$root/deploy/stage3/broker/mosquitto.conf" "$work/"
chmod 0755 "$work"; chmod 0644 "$work/mosquitto.conf"
install -d -m 0755 "$work/certs"
cat >"$work/override.yaml" <<EOF
services:
  mosquitto:
    container_name: stage3-mosquitto
    network_mode: !reset null
    ports:
      - "127.0.0.1:$wss_port:443"
      - "127.0.0.1:$mqtt_port:1883"
EOF

make_cert() { # 자체 서명 ECDSA P-256 — cert-sync.sh 가 놓는 것과 같은 이름 · 권한 · 소유자
  docker run --rm -v "$work/certs:/c" --entrypoint sh "$image" -c 'rm -f /c/privkey.pem /c/fullchain.pem' 
  openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 2 \
    -subj "/CN=$host" -addext "subjectAltName=DNS:$host" \
    -keyout "$work/certs/privkey.pem" -out "$work/certs/fullchain.pem" 2>/dev/null
  # 이 세션은 네임스페이스 root 라 1883 으로 chown 을 못 한다 — 도커(진짜 root)에게 시킨다. EC2 에서는 cert-sync.sh 가 직접 한다
  docker run --rm -v "$work/certs:/c" --entrypoint sh "$image" -c \
    'chown 1883:1883 /c/privkey.pem /c/fullchain.pem && chmod 0600 /c/privkey.pem && chmod 0644 /c/fullchain.pem'
}
served_fp() {
  openssl s_client -connect "127.0.0.1:$wss_port" -servername "$host" </dev/null 2>/dev/null |
    openssl x509 -noout -fingerprint -sha256 2>/dev/null | cut -d= -f2
}
file_fp() { docker run --rm -v "$work/certs:/c:ro" --entrypoint cat "$image" /c/fullchain.pem | openssl x509 -noout -fingerprint -sha256 | cut -d= -f2; }

log "== 1. 띄우기 ($image)"
make_cert
compose up -d >/dev/null 2>&1
for _ in $(seq 1 50); do [ -n "$(served_fp)" ] && break; sleep 0.2; done
[ "$(docker inspect -f '{{.State.Running}}' stage3-mosquitto)" = true ] || fail "mosquitto 가 안 떴다"
docker logs stage3-mosquitto 2>&1 | grep -i -E "listen|error|warn" | sed 's/^/   /'
[ "$(docker exec stage3-mosquitto sh -c 'ulimit -n')" = 65536 ] && log "nofile 65536"

log "== 2. 443 WSS"
[ "$(served_fp)" = "$(file_fp)" ] || fail "443 이 넣은 인증서를 안 낸다"
openssl s_client -connect "127.0.0.1:$wss_port" -servername "$host" </dev/null 2>/dev/null |
  grep -E "Peer signature type|Server Temp Key|Protocol *:|^ *Protocol|New, " | sed 's/^/   /'
openssl s_client -connect "127.0.0.1:$wss_port" -servername "$host" </dev/null 2>/dev/null |
  openssl x509 -noout -text | grep -E "Public Key Algorithm|ASN1 OID|NIST CURVE" | sed 's/^ */   /'
code=$(curl -sk -o /dev/null -m 3 -w '%{http_code}' --http1.1 \
  -H 'Connection: Upgrade' -H 'Upgrade: websocket' -H 'Sec-WebSocket-Version: 13' \
  -H 'Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==' -H 'Sec-WebSocket-Protocol: mqtt' \
  --resolve "$host:$wss_port:127.0.0.1" "https://$host:$wss_port/mqtt" || true)
[ "$code" = 101 ] || fail "/mqtt 웹소켓 업그레이드가 $code"
log "/mqtt 웹소켓 업그레이드 101"
# WSS 로 발행한 것을 1883 구독자가 받나 — 허브(443) → 수신(1883) 길
docker exec stage3-mosquitto sh -c 'mosquitto_sub -h 127.0.0.1 -p 1883 -t stage3/test -C 1 -W 10 >/tmp/got' &
sub=$!
sleep 0.5
# 이름은 실제 DNS 로 풀지 않고 127.0.0.1 로 묶는다(--add-host). 인증서 검증은 넣은 자체 서명 인증서로 한다
docker run --rm --add-host "$host:127.0.0.1" --network host -v "$work/certs:/c:ro" "$image" \
  mosquitto_pub -h "$host" -p "$wss_port" --ws -t stage3/test --cafile /c/fullchain.pem -m from-wss -q 1
wait "$sub" || fail "WSS 발행을 1883 에서 못 받았다"
[ "$(docker exec stage3-mosquitto cat /tmp/got)" = from-wss ] || fail "받은 내용이 다르다"
log "WSS 발행 → 1883 구독 받음"

log "== 3. 1883 탐침 (\$SYS/broker/uptime 한 통, 3초)"
t=$(date +%s%3N)
docker run --rm --network host "$image" \
  mosquitto_sub -h 127.0.0.1 -p "$mqtt_port" -i stage3-probe-test -t '$SYS/broker/uptime' -C 1 -W 3 | sed 's/^/   uptime: /'
log "탐침 $(( $(date +%s%3N) - t ))ms(컨테이너 기동 포함)"

log "== 4. 인증서 바꾸고 SIGHUP"
old=$(served_fp)
make_cert
new=$(file_fp)
docker kill -s HUP stage3-mosquitto >/dev/null
ok=""
for _ in $(seq 1 25); do [ "$(served_fp)" = "$new" ] && { ok=1; break; }; sleep 0.2; done
if [ -n "$ok" ]; then
  log "SIGHUP 뒤 443 이 새 인증서를 낸다 (${old:0:11}… → ${new:0:11}…)"
else
  fail "SIGHUP 뒤에도 옛 인증서다 — cert-sync.sh 가 재시작으로 넘어가야 한다"
fi
[ "$(docker inspect -f '{{.RestartCount}}' stage3-mosquitto)" = 0 ] || fail "다시 시작됐다"

log "== 끝 — 전부 통과"

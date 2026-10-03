#!/usr/bin/env bash
# 개발 서버 배포 전처리 — 공용 배포(_deploy.yml)가 compose pull/up 직전에 EC2 에서 부른다.
#
#   1. server.dev.env · .env 가 없으면 만든다(시크릿은 이 자리에서 난수, 운영 값 재사용 없음).
#      있으면 손대지 않는다 — 값을 바꾸려면 서버에서 지우고 다시 배포한다.
#   2. RESET_DB=true 면 postgres 볼륨을 지운다(이어지는 up 이 빈 DB 로 다시 띄우고
#      서버 CMD 의 alembic upgrade head 가 스키마를 새로 깐다).
#   3. Caddyfile · mosquitto.conf 가 지난 배포와 달라졌으면 떠 있는 컨테이너를 재시작한다
#      (바인드 마운트라 up -d 만으로는 다시 읽지 않는다).
#
# 입력(환경변수): COMPOSE_FILE · RESET_DB(true/false) · TEMPIO_IMAGE_TAG(compose 보간용)
# 작업 디렉터리: EC2 의 배포 디렉터리(~/tempio).
set -euo pipefail

: "${COMPOSE_FILE:?}"
: "${TEMPIO_IMAGE_TAG:?}"
RESET_DB="${RESET_DB:-false}"
compose() { docker compose -f "$COMPOSE_FILE" "$@"; }
rand() { openssl rand -hex 32; }

# ── 1. 시크릿 파일 ────────────────────────────────────────────────────────
if [ ! -f server.dev.env ]; then
  if [ -f .env ] && grep -q '^POSTGRES_PASSWORD=' .env; then
    # .env 만 남은 경우: DB 볼륨이 그 비밀번호로 초기화돼 있을 수 있으니 그대로 쓴다.
    PG_PASSWORD=$(sed -n 's/^POSTGRES_PASSWORD=//p' .env | head -n1)
  else
    PG_PASSWORD=$(rand)
    umask 077
    printf 'POSTGRES_DB=tempio\nPOSTGRES_USER=tempio\nPOSTGRES_PASSWORD=%s\n' "$PG_PASSWORD" > .env
  fi
  umask 077
  cat > server.dev.env <<EOF
TEMPIO_DATABASE_URL=postgresql+psycopg://tempio:${PG_PASSWORD}@postgres:5432/tempio
TEMPIO_API_KEY=$(rand)
TEMPIO_JWT_SECRET_KEY=$(rand)
TEMPIO_INVITE_CODE_HASH_SECRET=$(rand)
TEMPIO_ENABLE_DEV_AUTH_TOKEN=false
TEMPIO_ENVIRONMENT=dev
TEMPIO_ENABLE_DEV_DASHBOARD_AUTH=true
TEMPIO_DASHBOARD_COMMAND_ACK_TTL_SECONDS=30
TEMPIO_DEVICE_OFFLINE_THRESHOLD_SECONDS=90
TEMPIO_ZONE_SCHEDULE_TICK_SECONDS=300
TEMPIO_GOOGLE_OAUTH_CLIENT_ID=
TEMPIO_APPLE_CLIENT_ID=
TEMPIO_APPLE_IOS_CLIENT_ID=
TEMPIO_APPLE_TEAM_ID=
TEMPIO_APPLE_KEY_ID=
TEMPIO_APPLE_PRIVATE_KEY=
TEMPIO_APPLE_PRIVATE_KEY_PATH=
TEMPIO_KAKAO_APP_ID=
TEMPIO_APP_ENV=dev
TEMPIO_LOKI_URL=
TEMPIO_SERVICE_NAME=tempio-server
EOF
  echo "PREPARE server.dev.env 생성(키만: $(cut -d= -f1 server.dev.env | paste -sd, -))"
elif [ ! -f .env ]; then
  echo "PREPARE_FAILED server.dev.env 는 있는데 .env(POSTGRES_PASSWORD)가 없다 — 둘을 함께 지우고 다시 배포하라" >&2
  exit 1
fi

# ── 2. DB 초기화 ──────────────────────────────────────────────────────────
if [ "$RESET_DB" = "true" ]; then
  echo "PREPARE DB 초기화 — postgres 볼륨 삭제"
  # postgres 를 쓰는 것들을 먼저 내린다. 없으면 무해.
  compose rm --stop --force mock-hub server postgres
  docker volume rm -f "$(compose config --format json | python3 -c 'import json,sys; print(json.load(sys.stdin)["volumes"]["postgres-data"]["name"])')"
fi

# ── 3. 설정 파일이 바뀌었으면 재시작 ──────────────────────────────────────
sum_now=$(sha256sum Caddyfile mosquitto.conf)
sum_prev=$(cat .config.sha256 2>/dev/null || true)
if [ "$sum_now" != "$sum_prev" ]; then
  for svc in caddy mosquitto; do
    if [ -n "$(compose ps -q "$svc" 2>/dev/null)" ]; then
      echo "PREPARE 설정 변경 — $svc 재시작"
      compose restart "$svc"
    fi
  done
  printf '%s\n' "$sum_now" > .config.sha256
fi

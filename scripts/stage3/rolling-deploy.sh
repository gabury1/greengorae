#!/usr/bin/env bash
# 3단계 롤링 배포 — 앱 EC2 두 대(server)와 수집 EC2 두 대(수신 · 저장)를 한 대씩 새 이미지로 바꾼다. 파이(또는 CI)에서 돈다.
#
#   rolling-deploy.sh <이미지 태그> [--skip-migrate] [--only 1|2|app-N|ingest-N]
#     <이미지 태그>    ECR stage3-tempio 의 태그(stage3-<커밋 짧은 해시>)
#     --skip-migrate  스키마 올리기를 건너뛴다(이미 올렸을 때)
#     --only …        그 한 대만 바꾼다(1 · 2 는 app-1 · app-2)
#
# 순서:
#   0. 바꿀 대마다 새 이미지를 미리 받아 둔다(받기 실패면 아무것도 바꾸지 않고 멈춘다).
#   1. 스키마를 한 번 올린다 — DB EC2(MIGRATE_SLOT, 기본 1번)에서 새 이미지의 일회성 컨테이너(compose.db.yaml 의 migrate).
#      DB 주소는 db.stage3.internal 이라 그 DB EC2 가 주가 아니어도 주에 올린다. 롤링 중에는 옛 코드가 새 스키마에서 돈다.
#      승격 뒤 1번이 꺼져 있으면 MIGRATE_SLOT=2 로 부른다.
#   2. 앱 EC2 한 대씩: 다른 대가 ALB 에서 healthy 인지 본다 → 대상 그룹에서 뺀다 → target-deregistered 를 기다린다 →
#      앱(server)만 새 태그로 다시 만든다 →
#      **그 EC2 안에서** 127.0.0.1:8000 헬스를 본다(공개 주소로 보면 다른 대가 대답해 늘 통과한다) →
#      STABLE_SECONDS 동안 재시작 없이 도는지 본다 → .env 의 태그를 고친다 →
#      대상 그룹에 다시 넣는다 → target-in-service 를 기다린다 → 다음 대.
#   3. 수집 EC2 한 대씩: 다른 대의 수신 · 저장이 돌고 있는지 본다(공유 구독을 받아 줄 곳) →
#      수신 · 저장만 새 태그로 다시 만든다 → STABLE_SECONDS 동안 재시작 없이 도는지 본다 → .env 의 태그를 고친다.
#   한 대라도 실패하면 그 대를 이전 이미지로 되돌리고(앱이면 대상 그룹에 다시 넣고) 멈춘다. 다음 대는 건드리지 않는다.
#   스키마는 되돌리지 않는다 — 마이그레이션은 앞으로만 간다(옛 코드가 새 스키마에서 돌아야 한다).
#   DB EC2 의 postgres 는 건드리지 않는다(다른 compose 파일이다).
#
# 단계마다 「STEP <이름> start|ok|fail ms=…」를 남긴다(배포 중 끊김 측정). 기록은 STAGE3_LOG_DIR.
# 필요한 것: aws CLI(대상 그룹 빼기 · 넣기 · 헬스 — 개발 배포 역할 또는 파이 자격 증명), jq, ssh, 테라폼 출력값.
# 값은 scripts/stage3/lib.sh 머리말.
set -euo pipefail
# shellcheck source=scripts/stage3/lib.sh
. "$(dirname "$0")/lib.sh"

STABLE_SECONDS=${STABLE_SECONDS:-15}
HEALTH_TIMEOUT_SECONDS=${HEALTH_TIMEOUT_SECONDS:-120}

usage() {
  sed -n '3,7p' "$0" >&2
  exit 2
}
TAG=""
SKIP_MIGRATE=0
ONLY=""
while [ $# -gt 0 ]; do
  case "$1" in
    --skip-migrate) SKIP_MIGRATE=1 ;;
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
APP_SLOTS="1 2"
INGEST_SLOTS="1 2"
case "$ONLY" in
  "") ;;
  1 | 2) APP_SLOTS=$ONLY; INGEST_SLOTS="" ;;
  app-1 | app-2) APP_SLOTS=${ONLY#app-}; INGEST_SLOTS="" ;;
  ingest-1 | ingest-2) APP_SLOTS=""; INGEST_SLOTS=${ONLY#ingest-} ;;
  *) usage ;;
esac

start_run_log rolling-deploy
check_ssh_key
load_outputs
TG_ARN=$(out .target_group_arn)
log "배포 태그 $TAG · 대상 그룹 $TG_ARN · 차례 앱 ${APP_SLOTS:-없음} · 수집 ${INGEST_SLOTS:-없음} · 헬스 경로 $STAGE3_HEALTH_PATH"

target_state() { # $1 인스턴스 id
  aws elbv2 describe-target-health --target-group-arn "$TG_ARN" \
    --targets "Id=$1,Port=8000" --query 'TargetHealthDescriptions[0].TargetHealth.State' --output text
}

# 그 EC2 안에서 앱 헬스 — HEALTH_TIMEOUT_SECONDS 동안 2초마다
remote_health() { # $1 공인 IP
  rsh "$1" "for i in \$(seq 1 $((HEALTH_TIMEOUT_SECONDS / 2))); do
      if curl -fsS -o /dev/null -m 3 http://127.0.0.1:8000$STAGE3_HEALTH_PATH; then echo HEALTH_OK; exit 0; fi
      sleep 2
    done
    echo HEALTH_FAILED; exit 1"
}

# 컨테이너가 STABLE_SECONDS 동안 재시작 없이 도나 — 시작하자마자 죽는 것을 잡는다(수신 · 저장은 헬스 경로가 없다)
remote_stable() { # $1 공인 IP [$2 컨테이너 목록 — 기본 앱]
  rsh "$1" "snap() { for c in ${2:-$STAGE3_APP_CONTAINERS}; do docker inspect -f \"\$c {{.State.Running}} {{.RestartCount}}\" \"\$c\"; done; }
    a=\$(snap); sleep $STABLE_SECONDS; b=\$(snap)
    echo \"\$b\"
    if [ \"\$a\" != \"\$b\" ] || echo \"\$b\" | grep -q ' false '; then echo UNSTABLE; exit 1; fi
    echo STABLE"
}

# 그 역할의 서비스를 그 태그로 다시 만든다(--no-deps). 이미지는 0단계에서 받아 뒀다
# (되돌릴 때의 이전 이미지는 돌고 있던 것이라 기계에 있다 — 없으면 up 이 받는다)
remote_up() { # $1 공인 IP $2 태그 [$3 서비스 목록 — 기본 앱]
  rsh "$1" "$(remote_ecr_login)
    $(remote_compose "$2") up -d --no-deps --wait --wait-timeout 180 ${3:-$STAGE3_APP_SERVICES}" 2>&1 |
    sed 's/^/    | /'
}

remote_set_tag() { # $1 공인 IP $2 태그 — .env 의 TEMPIO_IMAGE_TAG 를 고친다(손으로 compose 를 부를 때 같은 태그가 뜨게)
  rsh "$1" "cd $STAGE3_REMOTE_DIR && sed -i 's/^TEMPIO_IMAGE_TAG=.*/TEMPIO_IMAGE_TAG=$2/' .env && grep -q '^TEMPIO_IMAGE_TAG=$2\$' .env"
}

register() { # $1 인스턴스 id
  aws elbv2 register-targets --target-group-arn "$TG_ARN" --targets "Id=$1,Port=8000"
  aws elbv2 wait target-in-service --target-group-arn "$TG_ARN" --targets "Id=$1,Port=8000"
}

# 실패한 대를 이전 태그로 되돌리고 다시 넣는다. 그리고 멈춘다
rollback_and_stop() { # $1 자리 $2 이전 태그 $3 까닭
  local n=$1 prev=$2 why=$3 ip iid
  ip=$(app_public_ip "$n")
  iid=$(app_instance_id "$n")
  log "실패 — app-$n: $why"
  if [ -z "$prev" ]; then
    log "이전 태그를 모른다 — app-$n 을 대상 그룹에서 뺀 채로 둔다. 손으로 확인하라"
    die "app-$n 배포 실패($why) · 되돌릴 태그 없음"
  fi
  step_begin "app-$n.rollback" "→ $prev"
  if remote_up "$ip" "$prev" && remote_health "$ip" >/dev/null && remote_set_tag "$ip" "$prev"; then
    step_end ok
    step_begin "app-$n.reregister"
    if register "$iid"; then step_end ok; else step_end fail "대상 그룹에 다시 못 넣었다 — 손으로 확인하라"; fi
  else
    step_end fail "되돌리기도 실패했다 — app-$n 은 대상 그룹 밖에 있다. 손으로 확인하라"
  fi
  die "app-$n 배포 실패($why) — $prev 로 되돌렸다. 다음 대는 건드리지 않았다"
}

# 수집 한 대를 이전 태그로 되돌린다. 그리고 멈춘다
rollback_ingest_and_stop() { # $1 자리 $2 이전 태그 $3 까닭
  local n=$1 prev=$2 why=$3 ip
  ip=$(ingest_public_ip "$n")
  log "실패 — ingest-$n: $why"
  [ -n "$prev" ] || die "ingest-$n 배포 실패($why) · 되돌릴 태그 없음 — 손으로 확인하라"
  step_begin "ingest-$n.rollback" "→ $prev"
  if remote_up "$ip" "$prev" "$STAGE3_INGEST_SERVICES" && remote_stable "$ip" "$STAGE3_INGEST_CONTAINERS" >/dev/null &&
    remote_set_tag "$ip" "$prev"; then
    step_end ok
  else
    step_end fail "되돌리기도 실패했다 — ingest-$n 을 손으로 확인하라"
  fi
  die "ingest-$n 배포 실패($why) — $prev 로 되돌렸다. 다음 대는 건드리지 않았다"
}

T0=$(now_ms)

# ── 0. 미리 받기 ─────────────────────────────────────────────
prepull() { # $1 이름 $2 공인 IP $3 서비스 목록
  step_begin "$1.prepull" "$TAG"
  if rsh "$2" "$(remote_ecr_login)
      $(remote_compose "$TAG") pull -q $3"; then
    step_end ok
  else
    step_end fail
    die "$1 이 $TAG 를 못 받았다 — 아무것도 바꾸지 않았다"
  fi
}
for n in $APP_SLOTS; do prepull "app-$n" "$(app_public_ip "$n")" "$STAGE3_APP_SERVICES"; done
for n in $INGEST_SLOTS; do prepull "ingest-$n" "$(ingest_public_ip "$n")" "$STAGE3_INGEST_SERVICES"; done

# ── 1. 스키마 올리기 ────────────────────────────────────────
if [ "$SKIP_MIGRATE" = 0 ]; then
  MIGRATE_SLOT=${MIGRATE_SLOT:-1}
  step_begin migrate "db-$MIGRATE_SLOT 에서 일회성 컨테이너"
  if rsh "$(db_public_ip "$MIGRATE_SLOT")" "$(remote_ecr_login)
      $(remote_db_compose "$TAG") run --rm -T migrate" 2>&1 |
    sed 's/^/    | /'; then
    step_end ok
  else
    step_end fail
    die "스키마 올리기 실패 — 앱은 하나도 바꾸지 않았다"
  fi
else
  log "스키마 올리기 건너뜀(--skip-migrate)"
fi

# ── 2. 앱 한 대씩 ───────────────────────────────────────────
for n in $APP_SLOTS; do
  ip=$(app_public_ip "$n")
  iid=$(app_instance_id "$n")
  other=$((3 - n))
  prev=$(rsh "$ip" "sed -n 's/^TEMPIO_IMAGE_TAG=//p' $STAGE3_REMOTE_DIR/.env" || true)
  log "── app-$n ($iid · $ip) 지금 ${prev:-?} → $TAG"
  if [ "$prev" = "$TAG" ]; then
    log "app-$n 은 이미 $TAG 다 — 건너뛴다"
    continue
  fi

  # 다른 대가 받고 있어야 뺀다 — 두 대가 다 빠지면 ALB 가 503 을 낸다
  step_begin "app-$n.precheck" "app-$other 가 healthy 인가"
  other_state=$(target_state "$(app_instance_id "$other")" || echo unknown)
  if [ "$other_state" != healthy ]; then
    step_end fail "app-$other=$other_state"
    die "app-$other 가 healthy 가 아니다($other_state) — app-$n 을 빼면 받을 곳이 없다. 아무것도 바꾸지 않았다"
  fi
  step_end ok "app-$other=healthy"

  step_begin "app-$n.deregister"
  aws elbv2 deregister-targets --target-group-arn "$TG_ARN" --targets "Id=$iid,Port=8000"
  if aws elbv2 wait target-deregistered --target-group-arn "$TG_ARN" --targets "Id=$iid,Port=8000"; then
    step_end ok
  else
    step_end fail
    rollback_and_stop "$n" "$prev" "target-deregistered 를 기다리다 시간이 다 됐다"
  fi

  step_begin "app-$n.up" "$TAG"
  if remote_up "$ip" "$TAG"; then step_end ok; else step_end fail; rollback_and_stop "$n" "$prev" "compose up(--wait) 실패"; fi

  step_begin "app-$n.health" "http://127.0.0.1:8000$STAGE3_HEALTH_PATH (그 EC2 안에서)"
  if remote_health "$ip" >/dev/null; then step_end ok; else step_end fail; rollback_and_stop "$n" "$prev" "헬스 실패"; fi

  step_begin "app-$n.stable" "${STABLE_SECONDS}초 동안 재시작 없음"
  if remote_stable "$ip" | sed 's/^/    | /'; then step_end ok; else step_end fail; rollback_and_stop "$n" "$prev" "앱이 다시 시작됐거나 멈췄다"; fi

  remote_set_tag "$ip" "$TAG" || rollback_and_stop "$n" "$prev" ".env 태그를 못 고쳤다"

  step_begin "app-$n.register"
  if register "$iid"; then step_end ok; else step_end fail; rollback_and_stop "$n" "$prev" "target-in-service 가 안 됐다"; fi
done

# ── 3. 수집 한 대씩 ─────────────────────────────────────────
for n in $INGEST_SLOTS; do
  ip=$(ingest_public_ip "$n")
  other=$((3 - n))
  prev=$(rsh "$ip" "sed -n 's/^TEMPIO_IMAGE_TAG=//p' $STAGE3_REMOTE_DIR/.env" || true)
  log "── ingest-$n ($ip) 지금 ${prev:-?} → $TAG"
  if [ "$prev" = "$TAG" ]; then
    log "ingest-$n 은 이미 $TAG 다 — 건너뛴다"
    continue
  fi

  # 다른 대의 수신이 돌아야 내린다 — 둘 다 내려가면 공유 구독을 받을 곳이 없다
  step_begin "ingest-$n.precheck" "ingest-$other 의 수신 · 저장이 도는가"
  if ! STABLE_SECONDS=0 remote_stable "$(ingest_public_ip "$other")" "$STAGE3_INGEST_CONTAINERS" >/dev/null; then
    step_end fail
    die "ingest-$other 의 수신 · 저장이 돌지 않는다 — ingest-$n 은 건드리지 않았다"
  fi
  step_end ok

  step_begin "ingest-$n.up" "$TAG"
  if remote_up "$ip" "$TAG" "$STAGE3_INGEST_SERVICES"; then step_end ok; else step_end fail; rollback_ingest_and_stop "$n" "$prev" "compose up(--wait) 실패"; fi

  step_begin "ingest-$n.stable" "${STABLE_SECONDS}초 동안 재시작 없음"
  if remote_stable "$ip" "$STAGE3_INGEST_CONTAINERS" | sed 's/^/    | /'; then step_end ok; else step_end fail; rollback_ingest_and_stop "$n" "$prev" "수신 · 저장이 다시 시작됐거나 멈췄다"; fi

  remote_set_tag "$ip" "$TAG" || rollback_ingest_and_stop "$n" "$prev" ".env 태그를 못 고쳤다"
done

log "DEPLOY_OK tag=$TAG · 전체 $(($(now_ms) - T0))ms"

# shellcheck shell=bash
# shellcheck disable=SC2034  # 여기 값들은 이 파일을 부르는 스크립트가 쓴다
# 3단계 배포 스크립트(bootstrap · rolling-deploy · promote-replica)가 같이 쓰는 것. 직접 돌리지 않는다.
#
# 바꿀 수 있는 값(환경 변수):
#   STAGE3_TF_DIR        테라폼 envs/dev 경로. 출력값을 `terraform -chdir=… output -json stage3` 로 읽는다
#   STAGE3_OUTPUTS_FILE  위 출력값을 저장해 둔 JSON 파일(있으면 테라폼을 부르지 않는다 — CI · 시험용)
#   STAGE3_SSH_KEY       EC2 키(테라폼 키 페어 tempio-dev-deploy 의 개인키)
#   STAGE3_SSH_USER      ubuntu
#   STAGE3_KNOWN_HOSTS   이 환경 전용 known_hosts. 기계를 다시 만들어 키가 바뀌면 이 파일만 지운다
#   STAGE3_REMOTE_DIR    EC2 배포 디렉터리(/home/ubuntu/tempio — cloud-init 이 만든다)
#   STAGE3_HEALTH_PATH   앱 헬스 경로(/api/v1/health/ready — DB 까지 확인한다)
#   STAGE3_LOG_DIR       실행 기록을 남길 곳(단계마다 시각 — 측정에 쓴다)
#   AWS_PROFILE · AWS_REGION  aws CLI 가 그대로 읽는다

STAGE3_TF_DIR=${STAGE3_TF_DIR:-$HOME/work/soma/greengorae/code/_stage3-infra/envs/dev}
STAGE3_OUTPUTS_FILE=${STAGE3_OUTPUTS_FILE:-}
STAGE3_SSH_KEY=${STAGE3_SSH_KEY:-$HOME/.ssh/tempio-dev-deploy}
STAGE3_SSH_USER=${STAGE3_SSH_USER:-ubuntu}
STAGE3_KNOWN_HOSTS=${STAGE3_KNOWN_HOSTS:-$HOME/.ssh/known_hosts.stage3}
STAGE3_REMOTE_DIR=${STAGE3_REMOTE_DIR:-/home/ubuntu/tempio}
STAGE3_HEALTH_PATH=${STAGE3_HEALTH_PATH:-/api/v1/health/ready}
STAGE3_LOG_DIR=${STAGE3_LOG_DIR:-$HOME/.local/state/stage3}
# ECR 계정 번호는 레포에 두지 않는다 — AWS_ACCOUNT_ID 환경변수(또는 STAGE3_ECR_REGISTRY 통째)로 준다
STAGE3_ECR_REGISTRY=${STAGE3_ECR_REGISTRY:-${AWS_ACCOUNT_ID:-<AWS_ACCOUNT_ID>}.dkr.ecr.ap-northeast-2.amazonaws.com}
# 역할마다 배포가 올리는 서비스(compose.app.yaml). 앱 EC2 는 server, 수집 EC2 는 수신 · 저장. DB 는 compose.db.yaml
STAGE3_APP_SERVICES="server"
STAGE3_APP_CONTAINERS="tempio-server"
STAGE3_INGEST_SERVICES="receiver store-worker"
STAGE3_INGEST_CONTAINERS="tempio-receiver tempio-store-worker"
AWS_REGION=${AWS_REGION:-ap-northeast-2}
export AWS_DEFAULT_REGION=$AWS_REGION

STAGE3_REPO_ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)

ts() { date '+%Y-%m-%dT%H:%M:%S.%3N%z'; }
now_ms() { date +%s%3N; }
log() { echo "$(ts) $*"; }
die() {
  echo "$(ts) 멈춤: $*" >&2
  exit 1
}

# 이 실행의 출력을 기록 파일에도 남긴다. $1 스크립트 이름
start_run_log() {
  mkdir -p "$STAGE3_LOG_DIR"
  STAGE3_RUN_LOG="$STAGE3_LOG_DIR/$1-$(date +%Y%m%d-%H%M%S).log"
  exec > >(tee -a "$STAGE3_RUN_LOG") 2>&1
  log "기록: $STAGE3_RUN_LOG"
}

# 단계 시각 — 「STEP <이름> start」 · 「STEP <이름> ok|fail ms=…」. 측정은 이 줄만 grep 하면 된다
step_begin() {
  STAGE3_STEP=$1
  STAGE3_STEP_T=$(now_ms)
  log "STEP $STAGE3_STEP start ${2:-}"
}
step_end() { # $1 ok|fail $2 덧붙일 말
  log "STEP $STAGE3_STEP $1 ms=$(($(now_ms) - STAGE3_STEP_T)) ${2:-}"
}

# ── 테라폼 출력값 ────────────────────────────────────────────
load_outputs() {
  if [ -n "$STAGE3_OUTPUTS_FILE" ]; then
    STAGE3_OUT=$(cat "$STAGE3_OUTPUTS_FILE")
  else
    command -v terraform >/dev/null || die "terraform 이 없다 — STAGE3_OUTPUTS_FILE 로 출력값 JSON 을 줘도 된다"
    STAGE3_OUT=$(terraform -chdir="$STAGE3_TF_DIR" output -json stage3) ||
      die "terraform output 을 못 읽었다($STAGE3_TF_DIR) — apply 가 끝났나?"
  fi
  [ "$(jq -r 'type' <<<"$STAGE3_OUT")" = object ] || die "출력값 stage3 가 객체가 아니다"
}
# out '.jq.경로' — 값이 없으면 멈춘다
out() {
  local v
  v=$(jq -er "$1" <<<"$STAGE3_OUT") || die "출력값에 $1 이 없다"
  printf '%s' "$v"
}
app_public_ip() { out ".apps[\"$1\"].public_ip"; }
app_private_ip() { out ".apps[\"$1\"].private_ip"; }
app_instance_id() { out ".apps[\"$1\"].instance_id"; }
broker_public_ip() { out ".brokers[\"$1\"].public_ip"; }
db_public_ip() { out ".dbs[\"$1\"].public_ip"; }
db_private_ip() { out ".dbs[\"$1\"].private_ip"; }
db_instance_id() { out ".dbs[\"$1\"].instance_id"; }
ingest_public_ip() { out ".ingests[\"$1\"].public_ip"; }
ingest_private_ip() { out ".ingests[\"$1\"].private_ip"; }

# ── SSH ──────────────────────────────────────────────────────
# 사용자 ~/.ssh/config 를 읽지 않는다(-F /dev/null) — 다른 기계 설정이 섞이지 않게
ssh_opts() {
  printf '%s\n' -F /dev/null -i "$STAGE3_SSH_KEY" -o IdentitiesOnly=yes -o BatchMode=yes \
    -o StrictHostKeyChecking=accept-new -o "UserKnownHostsFile=$STAGE3_KNOWN_HOSTS" \
    -o ConnectTimeout="${STAGE3_SSH_CONNECT_TIMEOUT:-10}" -o ServerAliveInterval=15 -o ServerAliveCountMax=4
}
# rsh <주소> <원격 명령> — 원격 bash 로 돈다. 표준 입력은 그대로 넘긴다
rsh() {
  local host=$1
  shift
  local opts
  mapfile -t opts < <(ssh_opts)
  # shellcheck disable=SC2029  # 명령은 일부러 여기서 펼쳐 %q 로 묶어 보낸다
  ssh "${opts[@]}" "$STAGE3_SSH_USER@$host" "bash -c $(printf '%q' "set -euo pipefail; $*")"
}
# rcopy <주소> <로컬 폴더> <원격 폴더> <항목…> — tar 로 묶어 보낸다(권한 유지). 원격 폴더는 있어야 한다
rcopy() {
  local host=$1 src=$2 dst=$3
  shift 3
  tar -C "$src" -czf - "$@" | rsh "$host" "tar -C $(printf '%q' "$dst") -xzf -"
}

check_ssh_key() {
  [ -r "$STAGE3_SSH_KEY" ] || die "SSH 키가 없다: $STAGE3_SSH_KEY (테라폼 키 페어 tempio-dev-deploy 의 개인키 — STAGE3_SSH_KEY 로 준다)"
}

# 원격에서 ECR 에 로그인하는 명령(인스턴스 역할로)
remote_ecr_login() {
  echo "aws ecr get-login-password --region $AWS_REGION | docker login --username AWS --password-stdin $STAGE3_ECR_REGISTRY >/dev/null"
}
# 원격 배포 디렉터리에서 compose 를 부르는 명령의 앞부분. $1 을 주면 그 태그로 보간한다 —
# 태그는 docker compose 바로 앞에 붙어야 한다(「TAG=x cd … && docker compose」면 cd 에만 걸린다)
remote_compose() { # [태그] — 앱 · 수집 EC2(compose.app.yaml)
  echo "cd $STAGE3_REMOTE_DIR && ${1:+TEMPIO_IMAGE_TAG=$1 }docker compose -f compose.app.yaml"
}
remote_db_compose() { # [태그] — DB EC2(compose.db.yaml). 태그는 스키마 올리기(migrate)만 쓴다
  echo "cd $STAGE3_REMOTE_DIR && ${1:+TEMPIO_IMAGE_TAG=$1 }docker compose -f compose.db.yaml"
}

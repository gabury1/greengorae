# 개발 서버 배포 (tempio-dev · TG-284)

`api-dev.greengorae.com` · `mqtt-dev.greengorae.com` 에 서는 개발 스택.
**개발 서버는 언제든 날아갈 수 있고 절대 신뢰하지 않는다**(팀 합의 2026-10-02) — 데이터는 언제든
지우고, 백업·알림·리포트에 쓰지 않는다. 운영 자격(DB·시크릿)을 여기 두지 않는다.

**개발은 자기 ECR·역할·키를 쓴다(판 문서 C5)** — 저장소 `tempio-server-dev` · GHA 역할 `tempio-gha-ecr-push-dev` ·
EC2 프로파일 `tempio-dev-ec2-profile` · SSH 키 `<SSH_KEY_NAME>`. 운영 저장소·역할·키에는 닿지 않는다.

판 문서: 팀 레포 `memory/desk/euns/greengorae/개발 서버와 기기 차고지 (TG-284·TG-307).md`

## 무엇이 어디서 정해지나

| 겹 | 어디 | 무엇 | 언제 도나 |
|---|---|---|---|
| ① 테라폼 | `greengorae-infra` 레포 `envs/dev` | 기계: EC2(t4g.micro arm64) · 보안그룹(22·80·443) · EIP · DNS(`api-dev` 프록시, `mqtt-dev` 직결) | `terraform apply` 할 때 |
| ② cloud-init | `greengorae-infra` `modules/server/cloud-init.sh` | OS: 스왑 1GB · Docker · compose · awscli · 빈 `~/tempio` | 첫 부팅 한 번 |
| ③ 이 워크플로 | `.github/workflows/deploy-dev.yml` → `_deploy.yml` | 앱: 이미지(`tempio-server-dev:dev-<sha>`) · 이 디렉터리의 파일 · `server.dev.env` | develop push / 수동 실행 |

이 디렉터리에서 서버 `~/tempio/` 로 가는 것 — 운영(`deploy/prod/`)과 같은 방식이다. compose·Caddyfile·mosquitto.conf 는 서버 파일과 바이트가 다를 때만 `.bak-<시각>` 을 남기고 교체하고 caddy·mosquitto 는 그때만 restart 한다. `prepare.sh` 는 매번 덮어쓴다:

| 레포 | 서버 | 무엇 |
|---|---|---|
| `compose.dev.yaml` | `compose.dev.yaml` | postgres · mosquitto · server · mock-hub · caddy. 메모리 상한 포함 |
| `Caddyfile` | `Caddyfile` | `api-dev` → server:8000 · `mqtt-dev` → mosquitto:9001 |
| `mosquitto.conf` | `mosquitto.conf` | 운영과 같다 — 1883 내부 · 9001 웹소켓 · 익명 허용 |
| `prepare.sh` | `prepare.sh` | pull 전에 돈다: 시크릿 파일 생성 · DB 초기화 |

서버에서 만들어지고 배포가 **덮어쓰지 않는** 것:

| 서버 | 무엇 |
|---|---|
| `server.dev.env` | 앱 환경변수. 첫 배포 때 `prepare.sh` 가 난수 시크릿으로 만든다. 키 목록은 `server.dev.env.example` |
| `.env` | `POSTGRES_PASSWORD` (compose 보간용). `server.dev.env` 와 함께 만들어진다 |
| `.deployed_tag` | 마지막으로 배포된 태그 |

시크릿을 갈고 싶으면 서버에서 `server.dev.env` 와 `.env` 를 **함께** 지우고 DB 초기화로 다시 배포한다
(postgres 비밀번호는 볼륨을 처음 만들 때만 먹는다).

## 배포

| 언제 | 어떻게 |
|---|---|
| `develop` 에 들어가면 | 자동. test → arm64 빌드 → ECR(`tempio-server-dev:dev-<sha>`) → SSH 배포 → 스모크 |
| 다른 가지를 올려 보고 싶으면 | Actions → **Deploy dev** → Run workflow → 「Use workflow from」에서 가지 선택 |

- 태그는 `dev-<sha>` 하나뿐이다. **`latest` 는 절대 올리지 않는다** — 운영 compose 기본 태그가 `latest` 다.
- 롤백하지 않는다. 실패하면 빨갛게 끝나고 서버는 그 상태로 둔다.
- 스모크: `https://api-dev.greengorae.com/openapi.json` 200 · `https://mqtt-dev.greengorae.com/mqtt`
  웹소켓 업그레이드 101(인증서 검증 포함).
- 개발 배포는 한 줄로 선다(`concurrency: deploy-dev`). 가지가 달라도 동시에 두 개가 돌지 않는다.

### DB 초기화

마이그레이션은 앞으로만 간다. develop 보다 앞선 가지를 올렸다가 develop 으로 돌아오면 DB 리비전이
코드에 없어 서버가 못 뜬다. 그때 **Run workflow 에서 「DB 초기화」를 켜고** 실행한다 —
`prepare.sh` 가 server·mock-hub·postgres 를 내리고 postgres 볼륨을 지운다. 이어지는 `up` 이 빈 DB 로
띄우고 서버 CMD 의 `alembic upgrade head` 가 스키마를 새로 깐다. push 배포에서는 켜지지 않는다.

## 서버에서 손으로 볼 때

```bash
ssh -i ~/.ssh/<SSH_KEY_FILE> ubuntu@<EC2_PUBLIC_IP>
cd ~/tempio
export AWS_ACCOUNT_ID=<AWS_ACCOUNT_ID>        # compose 의 ECR 주소가 보간한다
export TEMPIO_IMAGE_TAG=$(cat .deployed_tag)   # compose 파일에 태그 기본값이 없다 — 없으면 compose 가 멈춘다
docker compose -f compose.dev.yaml ps
docker compose -f compose.dev.yaml logs -f server mock-hub
```

## 모커

### 서버 안의 기본 모커 (`mock-hub` 서비스)

서버와 같은 이미지로 늘 떠 있다. 내부 `mosquitto:1883` 평문으로 붙고 MAC 은 기본값
(허브 `AA:BB:CC:DD:EE:01`, 노드 `aa:bb:cc:dd:ee:11`·`:12`)이다. 서버는 **대장에 없는 기기의 보고를
버리므로** 빈 DB 에서는 보고가 쌓이지 않는다. 대장·매장을 깔려면 서버에서 seed 를 돌린다:

```bash
# 내 컴퓨터에서
scp -i ~/.ssh/<SSH_KEY_FILE> scripts/seed-live.sh ubuntu@<EC2_PUBLIC_IP>:~/tempio/
# 개발 서버에서
cd ~/tempio && ADMIN_EMAIL=<관리자 이메일> bash seed-live.sh        # 매장 1 · 관리자 1 · 위 MAC 셋 대장 등록
```

seed 가 넣는 관리자가 있어야 대시보드 인증 우회(`TEMPIO_ENABLE_DEV_DASHBOARD_AUTH=true`, 운영과 같은
설정)가 통과한다 — 관리자가 하나도 없으면 대시보드 API 가 403 이다.

### 바깥에서 붙이는 모커 (파이·노트북)

실허브처럼 `wss://mqtt-dev.greengorae.com/mqtt` 로 붙는다(Caddy 가 경로 구분 없이 9001 로 넘긴다).
여럿 띄울 때는 **허브 MAC 과 노드 MAC 앞자리를 함께 바꾼다** — 앞자리를 안 바꾸면 노드가 겹친다.

```bash
PYTHONPATH=. uv run python scripts/mock_hub.py \
  --broker-url wss://mqtt-dev.greengorae.com/mqtt \
  --hub-mac 02:00:00:00:01:01 --node-mac-prefix 02:00:00:00:01: \
  --register --api-base https://api-dev.greengorae.com
```

`--register` 는 쓸 MAC 들을 대장(`POST /api/v1/dashboard/devices`)에 올린다. 대시보드 인증 우회가 켜져
있어 토큰이 없어도 되지만 seed 의 관리자가 있어야 한다(위).

실물 허브는 개발 주소로 다시 구운 펌웨어(`hub-dev` 빌드 변형, 판 문서 D9)로 붙는다.

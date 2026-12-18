# 그린고래 서버

매장 에어컨을 5분마다 알아서 맞춰 주는 IoT 서비스 「그린고래」의 서버 코드다. 사장님이 에어컨을 계속 확인하고 만지지 않아도, 서버가 매장 온도를 보고 에어컨을 대신 조작한다.

이 저장소는 팀 레포(비공개)의 공개 사본이다. 세 명이 만들었고, 나는 서버 · 인프라 · 운영을 맡았다. 팀 레포 기준 서버 커밋 951개 중 854개(90%)가 내 것이다. 파일럿 매장 한 곳에 설치해 실제로 돌렸다. 파일럿 매장은 EC2 한 대 구성으로 운영했고, 아래의 확장 구성은 허브 5만 대 부하 시험 환경에서 검증했다.

- 기간: 2026-05 ~ 11 (소프트웨어 마에스트로 17기 메인 프로젝트)
- 서버: Python 3.12 · FastAPI · SQLAlchemy 2 · PostgreSQL 17(TimescaleDB) · MQTT
- 인프라: AWS(ALB · EC2 · Lambda · SQS · EventBridge) · Docker Compose · GitHub Actions
- 공개 사본에는 서버 코드, 배포 파일, 관측 설정, 설계 문서가 있다. 테라폼 레포와 부하 시험 도구는 따로 있고 여기에 없다

## 한 바퀴

센서 노드가 온습도를 재고, 리모컨 노드가 적외선으로 에어컨을 조작한다. 둘은 블루투스(BLE)로 매장의 허브에 묶이고, 허브가 MQTT 로 서버와 통신한다.

5분마다 이렇게 돈다.

1. 센서 값이 허브를 거쳐 서버로 올라간다(센서 보고)
2. 서버가 매장마다 에어컨을 켤지 · 끌지 · 몇 도로 할지 정한다
3. 명령이 허브를 거쳐 리모컨 노드로 가서 에어컨을 조작한다(정각 명령)
4. 허브가 받았다는 응답을 보내면 서버가 에어컨 상태를 고쳐 적는다

## 구조

```mermaid
flowchart LR
  subgraph STORE[매장]
    SN[센서 노드]
    IR[리모컨 노드 - 에어컨]
    HUB[허브]
    SN -- BLE --> HUB
    IR -- BLE --> HUB
  end

  HUB -- MQTT --> BRK[브로커 주]
  BRK -. 장애 시 고정 IP 넘겨받기 .- BRK2[브로커 대기]

  BRK --> RCV[보고 받기 서버]
  RCV --> Q1[SQS 보고 큐]
  Q1 --> STW[저장 워커]
  STW --> DBP[(DB 주 + TimescaleDB)]
  DBP -- 복제 --> DBR[(DB 복제본)]

  EB[EventBridge 5분] --> SCH[스케줄러 Lambda]
  SCH -- 매장을 버킷 256개로 --> Q2[SQS 명령 큐]
  Q2 --> CTL[제어 Lambda]
  CTL --> BRK
  BRK -- 명령 --> HUB
  SCH --> DBP
  CTL --> DBP

  EB2[EventBridge 1분] --> WD[와치독 Lambda]
  WD -- 1분 넘게 안 나간 명령을 다시 넣는다 --> Q2

  APP[사장님 앱] --> ALB[ALB]
  ALB --> A1[앱 서버 1]
  ALB --> A2[앱 서버 2]
  A1 --> DBP
  A2 --> DBP
```

| 흐름 | 지나는 길 |
|---|---|
| 센서 보고(상시) | 허브 → 브로커 → 보고 받기 서버 → SQS → 저장 워커 → DB |
| 정각 명령(5분마다 한꺼번에) | EventBridge → 스케줄러 Lambda → SQS → 제어 Lambda → 브로커 → 허브 |
| 명령 응답 | 허브 → 브로커 → 보고 받기 서버 → SQS → 저장 워커 |
| 놓친 명령 | 와치독 Lambda 가 1분 넘게 안 나간 명령을 큐에 다시 넣는다 |
| 사장님 앱 | ALB → 앱 서버 두 대 → DB |

하나가 죽어도 버티게 앱은 두 대, DB 는 주 + 복제본, 브로커는 주 + 대기로 뒀다.

## 구조가 이렇게 된 이유

처음부터 이 그림이 아니었다. 처음에는 EC2 한 대에 FastAPI 프로세스 하나가 사장님 앱 요청, 센서 보고 받기, 5분 제어를 모두 맡았다. 관측 서버만 따로 한 대 뒀다. 세 명이 다룰 수 있는 가장 싼 구성이었다.

1. **재 봤다.** 확장에 대비해 운영 사양을 그대로 재현하고 병목을 쟀다. DB 실행 시간은 5분 제어의 2%뿐이었고, 대부분은 DB 왕복과 전체 훑기였다.
2. **구조는 두고 쿼리부터 고쳤다.** 같은 EC2 에서 SQL 만 고쳐 전후를 쟀다. 앱 응답 p95 873ms → 89ms(앱 요청만 보낸 시험, 구조 변경 없음).
3. **그래도 한계가 구조에 있었다.** 5분 제어가 허브 200대에 명령을 다 보내는 시간은 10.0 ~ 10.4초에서 5.9 ~ 6.2초로 줄었을 뿐이다(EC2 t4g.small 한 대에 서버 · 브로커 · DB 를 함께 둔 구성). 센서 보고 받기가 5분 제어 · 배포와 같은 프로세스에 묶여 있어서, 제어나 배포가 돌 때 센서 보고가 멈췄다. 문제는 쿼리가 아니라 프로세스 구조였다.
4. **프로세스를 나누고 큐를 끼웠다.** 앱 · 보고 받기 · 저장 · 스케줄러 · 제어 · 와치독 여섯 프로세스와 SQS 큐 여섯으로 나눴다. 스케줄러 · 제어 · 와치독은 Lambda 로 올렸다.

서버를 헥사고날(Ports & Adapters)로 짜 두고 import-linter 가 CI 에서 레이어 규칙을 지키게 했기 때문에, 보고 받기를 처음 떼어 낼 때 도메인과 유즈케이스 코드는 0줄 바뀌었다. 큐 포트 하나를 두고 SQS 어댑터와 진입점을 새로 만든 게 전부다. 이 저장소의 `app/entrypoints/` 가 그 진입점들이다. 나머지 프로세스를 나눌 때는 명령 번호 방식처럼 설계 자체를 바꿔야 해서 도메인도 함께 바뀌었다.

## 고른 것과 버린 것

| 고른 것 | 버린 것 | 이유 |
|---|---|---|
| 브로커 주 + 대기(고정 IP 넘겨받기) | 브로커 클러스터 | 막을 것은 단일 장애점이었고, 세 명이 클러스터를 운영하기엔 부담이 컸다 |
| EC2 | ECS | 세 명 팀이 다룰 수 있는 범위로 한정했다 |
| EC2 에 DB 직접 설치(TimescaleDB) | RDS | TimescaleDB 압축이 필요했다. 운영 백업으로 재니 센서 행당 342B → 41B 였다 |
| 명령 번호를 허브별로 | 전역 카운터 | 워커가 여럿이면 번호가 충돌한다 |
| 목표를 운영 약속 1분으로 | 요구사항의 10초 | 단계별 부하 시험에서 잰 값을 보고 고쳐 잡았다 |

## 측정 결과와 한계

정각 명령과 센서 보고를 함께 올리는 부하 시험을 단계별로 했다. 트래픽은 이런 모양이다. 5분마다 정각에 명령이 한꺼번에 나가고(허브 1대당 2건, 허브 5만 대면 10만 건), 그동안 센서 보고가 5분 주기로 고르게 들어온다(허브 5만 대면 초당 약 333건).

**허브 5만 대 (12월)**

- 구성: DB m7g.2xlarge 한 대 · 브로커 m7g.2xlarge 한 대 · 보고 받기 서버 m7g.large 2대, 시험 시간 15분
- 정각 명령: 5분 제어 세 번 모두 명령 10만 건이 발동 뒤 24.8 · 23.6 · 24.9초(평균 약 24초)에 모든 허브에 닿았다. 기준은 발동 뒤 30초였다
- 센서 보고: 같은 15분 동안 보낸 300,003건을 하나도 잃지 않았다

**여기까지 온 길**

11월에는 버스트형 서버(t4g)로 허브 2천 대에서 2만 대까지 올리며, 단계마다 막힌 곳을 재서 고쳤다.

- 허브 5천 대에서 DB 가 앱과 같은 EC2 에서 CPU 70% 를 넘겨 DB 를 전용 EC2 로 뺐다
- 허브 1만 대에서 DB CPU 가 99% 에 닿았고 센서 보고 100,000건 중 45,724건을 잃었다. 보고와 응답을 함께 받는 세션의 대기열이 넘쳐 브로커가 버렸다
- 허브 2만 대에서 DB CPU 가 100% 에 닿았다. 정각 명령이 정각 뒤 약 96 ~ 101초에 모든 허브에 닿았다(11월 기준은 정각 뒤 1분)

12월에 DB 를 8코어(m7g.2xlarge)로 키우고, 느린 쿼리와 N+1 을 고치고, 명령 상태를 캐시(Valkey)로 옮겨 다시 쟀다. 그 결과가 위의 허브 5만 대다.

- 12월에는 서버도 키웠기 때문에, 이 숫자를 쿼리 · 캐시만의 효과로 읽으면 안 된다
- 11월 숫자는 「정각 뒤」, 12월 숫자는 「발동 뒤」로 재는 시작점이 다르다. 두 숫자를 그대로 빼서 개선 폭으로 읽으면 안 된다

**재지 못한 것 · 아직 모르는 것**

- 허브 5만 대 회차의 종합 판정은 무효였다. 부하기 한 대의 지연이 한 표본에서 기준(100ms)을 넘었다
- 같은 회차에서 사장님 앱 요청은 거의 다 시간 초과였다. 앱 쪽은 12월에 고친 것이 없어서, 서비스 전체가 버텼다고 말할 수 없다. 이 시험으로 말할 수 있는 것은 정각 명령과 센서 보고 두 흐름뿐이다
- 이 회차의 센서 보고 저장 p95 는 189초였다. 유실은 0이지만 원인은 아직 보지 않았다
- 허브 5만 대를 넘는 규모는 재지 않았다
- 12월 시험 구성에는 이중화(DB 복제본 · 대기 브로커)를 넣지 않았다

## 기술 스택

| 영역 | 쓴 것 |
|---|---|
| 서버 | Python 3.12 · FastAPI · SQLAlchemy 2 · Alembic · aiomqtt / paho-mqtt · boto3 · Valkey 클라이언트 |
| DB | PostgreSQL 17 + TimescaleDB(압축 · 보존) · 읽기 복제본 |
| 메시징 | MQTT · SQS · EventBridge Scheduler |
| 실행 | EC2(arm64) · Lambda(컨테이너 이미지) · ALB · Docker Compose |
| 배포 | GitHub Actions(OIDC → ECR) · healthcheck 게이트 · 실패 시 자동 롤백 |
| 관측 | Loki · Grafana · Prometheus · CloudWatch → Slack 알람 |
| 품질 | pytest · import-linter(레이어 규칙 계약 4개) · ruff format · 마이그레이션 검사 |

## 디렉터리

```
app/
  core/
    domain/        도메인 모델과 서비스. 프레임워크와 DB 를 모른다
    application/   유스케이스(제어 · 기기 · 매장 · 구역 · 인증 등)
    ports/         core 가 바깥에 요구하는 인터페이스
    adapters/      inbound(HTTP · MQTT) / outbound(DB · MQTT 발행 · SQS · 캐시)
  entrypoints/     프로세스별 진입점: receiver · store_worker · scheduler · control_worker · watchdog 등
  common/          설정 · 공통 예외 · 로깅 · 조립(container)
migrations/        Alembic 마이그레이션
packages/          greengorae-forecast: 스케줄러가 쓰는 온도 예측 모델 패키지
deploy/            운영 · 개발 · 확장 구성(stage3)의 compose 와 배포 스크립트
infra/             로컬용 Mosquitto · ElasticMQ 설정
observability/     Loki · Grafana 설정과 알람 규칙
scripts/           모의 허브 · 스키마 검사 · 확장 구성 부트스트랩 스크립트
docs/              API 계약 · DB 설계 · 설계 문서
tests/             unit · integration · wire
.github/workflows/ 테스트 · 빌드 · 배포 파이프라인
```

의존 방향은 adapters → application → domain.services → ports → domain.models 한 방향이고, CI 의 `lint-imports` 가 어기면 막는다.

설계 문서: [server-architecture.md](docs/design/server-architecture.md) (왜 헥사고날인가, 결정의 이유. 2026-07 기준이라 프로세스 분리 이전의 구조를 설명한다) · [EventBridge 스케줄](deploy/aws/eventbridge-schedules.md) · [API 라우팅](docs/api/backend-api-routing.md) · [코드 규약 점검표](docs/design/code-conventions-checklist.md)

## 로컬에서 실행

Docker 와 [uv](https://docs.astral.sh/uv/) 가 필요하다.

```bash
cp .env.example .env     # 값을 채운다. 시크릿은 커밋하지 않는다
make up                  # PostgreSQL + Mosquitto + 서버 (compose.yaml)
make logs                # 로그 보기
make down                # 내리기(볼륨은 남는다)
```

프로세스를 나눈 구성(보고 받기 · 저장 · 스케줄러 · 제어 · 와치독 워커, SQS 대신 ElasticMQ, 캐시 Valkey)은 `workers` 프로파일로 띄운다.

```bash
docker compose --profile workers up -d
docker compose --profile mock up -d     # 모의 허브(실제 기기 없이 MQTT 흐름 확인)
```

테스트와 검사(CI 와 같은 명령)

```bash
uv sync --frozen
uv run lint-imports      # 레이어 규칙
uv run pytest -q
```

서버를 컨테이너 없이 띄울 때는 `uv run alembic upgrade head` 뒤 `uv run uvicorn app.main:app --port 8000`.

# tempio-server

그린고래 서버 — 매장 에어컨 온도 최적화 IoT 백엔드 (SOMA 17기).

## 레포 구조
```
tempio-server/
├── app/
│   ├── main.py          <- Composition root + lifespan DI
│   ├── common/          <- 앱 전역 지원 코드 (도메인 규칙이 아님)
│   │   ├── config.py    <- Settings (env prefix: TEMPIO_)
│   │   ├── container.py <- AppContainer + app object graph builder
│   │   ├── constants.py <- MQTT topic 등 여러 모듈에서 공유하는 상수
│   │   ├── dependencies.py <- FastAPI Depends() provider (container에서 꺼내 반환)
│   │   ├── response.py  <- JSON 응답 envelope helper
│   │   └── error/       <- 공통 예외, 에러 코드, FastAPI exception handlers
│   └── core/            <- Tempio 핵심 기능 (hexagonal core)
│       ├── domain/      <- 도메인 모델과 핵심 서비스
│       ├── application/ <- 유스케이스 orchestration
│       │   └── auth/    <- 인증/매장 연결 usecase
│       ├── ports/       <- core가 외부에 요구하는 인터페이스
│       └── adapters/    <- 외부 기술 연결 구현체
│           ├── inbound/ <- HTTP/MQTT처럼 앱 안으로 들어오는 입력
│           │   ├── api_v1_router.py
│           │   ├── auth_router.py
│           │   ├── mobile_router.py
│           │   ├── dashboard_router.py
│           │   ├── device_router.py
│           │   └── dto/       <- HTTP Request/Response DTO
│           └── outbound/ <- Postgres 저장, MQTT 발행처럼 앱 밖으로 나가는 출력
├── migrations/          <- Alembic migrations
├── scripts/
│   └── db_schema_smoke.py <- DB schema smoke test
├── tests/               <- pytest 테스트
├── pyproject.toml       <- Python 3.12 + uv dependencies
├── alembic.ini          <- DB migration config
├── Dockerfile
├── compose.yaml         <- 전체 로컬 런타임 스택 (Postgres + Mosquitto + FastAPI)
├── infra/
│   └── mosquitto/config/mosquitto.conf <- Mosquitto broker 설정
└── docs/
```

## 아키텍처

헥사고날 아키텍처 (Ports & Adapters).

FastAPI router 구조와 URL prefix 기준은 `docs/api/backend-api-routing.md`를 source of truth로 둔다.

`app/main.py`는 `Settings`를 읽고 `build_app_container()`로 앱 객체 그래프를 만든 뒤 `app.state.container`에 저장한다. repository, MQTT publisher/subscriber, domain service, usecase 조립은 `app/common/container.py`의 `AppContainer`/`build_app_container()`가 담당한다. `app/common/dependencies.py`는 `Request`에서 container를 꺼내 router에 필요한 객체를 반환한다.

```
FastAPI ←─ MQTT ─→ Mosquitto 브로커 ←─ MQTT over WSS ─→ 허브(ESP32)
(RPi)                (RPi)         Cloudflare tunnel       (매장)
```

## 실행

```bash
# 직접 실행
uv run alembic upgrade head
uv run uvicorn app.main:app --host 0.0.0.0 --port 8000

# Docker Compose (Postgres + Mosquitto + 서버 함께)
make up
```

## Cloudflare 터널
| 도메인 | 대상 | 용도 |
|--------|------|------|
| `api.yuumi.wiki` | localhost:8000 | FastAPI 서버 |
| `mqtt.yuumi.wiki` | localhost:9001 | Mosquitto WebSocket |

## 인증

채널마다 자격이 다르다 — **한 줄로 "API 키다" 라고 말할 수 없다.**

| 채널 | 자격 | 진입점 |
|---|---|---|
| 대시보드 (관리자) | Bearer 토큰 → `DashboardSession` | `dashboard_router` · `device_router` |
| 모바일 (사장님) | Bearer 토큰 → `MobileSession` | `mobile_router` |
| 내부 전용 | `X-API-Key` + `hmac.compare_digest` | `auth_router` 의 dev 토큰 발급 하나 |
| 허브(ESP32) | MQTT — HTTP 로 서버를 부르지 않는다 | `mqtt_subscriber` |

⚠️ `device_router` 는 2026-08-04 에 전역 API 키에서 **관리자 세션**으로 옮겼다
(`255a7ba`·`4f38125`). 전역 키 한 개에는 누가 눌렀는지가 없어 허브·노드 리셋 같은
되돌릴 수 없는 동작에 감사가 성립하지 않았다. 지금은 명령마다 `member_id` 가 남는다.

API 키 검증자는 두 벌이고 **뜻이 다르다** — `get_api_key_verifier` 는 키 미설정 시
통과시키고(fail-open), `get_required_api_key_verifier` 는 거부한다(fail-closed).
보안이 켜져야 하는 자리에는 후자를 쓴다.

## 기능 구현 사이클

한 기능을 구현할 때마다 다음 사이클을 반드시 진행한다.

1. 기능 분석
   - 이 기능이 어떤 사용자/시스템 동작인지 먼저 정리한다.
   - 참조해야 할 source of truth 문서, DB 테이블, router/usecase/port 경계를 확인한다.
   - 입력, 출력, 저장/조회 대상, 인증/권한 조건을 명확히 한다.
2. 엣지 케이스와 기본 테스트 생성
   - 정상 케이스 1개 이상을 테스트로 먼저 작성한다.
   - 거부/검증/권한/빈 데이터/경계값 같은 엣지 케이스를 가능한 한 함께 작성한다.
   - 새 usecase, DTO, router, repository 동작에는 해당 레벨의 테스트를 둔다.
3. RED 검증
   - 구현 전에 새 테스트를 실행해서 실패를 확인한다.
   - 실패 이유가 오타나 import 문제가 아니라 "기능이 아직 없기 때문"인지 확인한다.
4. 구현
   - 테스트를 통과시키는 최소 범위로 구현한다.
   - unrelated refactor, 파일명 변경, 문서 범위 확대는 섞지 않는다.
5. GREEN 검증
   - 해당 테스트를 다시 실행해 통과를 확인한다.
   - 관련 전체 테스트와 컴파일/import 검증을 실행한다.
   - 실패나 warning이 있으면 원인과 잔여 위험을 보고한다.

즉, `기능 분석 -> 엣지 케이스/기본 테스트 생성 -> RED 확인 -> 구현 -> 테스트 검증` 흐름 없이 기능 구현을 완료했다고 말하지 않는다.

## 작업 시 주의
- 환경변수 prefix는 `TEMPIO_` (`app/common/config.py`의 Settings 참조)
- 런타임 저장소는 `TEMPIO_DATABASE_URL`의 PostgreSQL을 사용한다.
- `.env`에 시크릿 포함 — 커밋 금지
- 펌웨어 레포: [T-Gates/tempio](https://github.com/T-Gates/tempio)

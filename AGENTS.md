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
├── pyproject.toml
├── alembic.ini
├── Dockerfile
├── compose.yaml         <- 전체 로컬 런타임 스택 (Postgres + Mosquitto + FastAPI)
├── infra/
│   └── mosquitto/config/mosquitto.conf <- Mosquitto broker 설정
└── docs/
```

## 아키텍처

헥사고날 아키텍처 (Ports & Adapters).

### 폴더 역할

- `app/main.py`: composition root entrypoint. `Settings`를 읽고 `build_app_container()`로 앱 객체 그래프를 만든 뒤 `app.state.container`에 한 번만 저장한다. lifespan에서 MQTT publisher/subscriber 시작·종료를 관리하고 FastAPI router를 등록한다.
- `app/common`: 핵심 비즈니스 규칙이 아니라 앱 전체에서 재사용되는 지원 코드다. `response.py`는 API 응답을 `{"status": 200, "data": ..., "message": null}` 형태로 감싸는 helper다.
- `app/common/container.py`: repository, MQTT publisher/subscriber, domain service, usecase를 `AppContainer` 하나로 묶는 composition helper다. FastAPI `app.state`에는 개별 usecase를 여러 개 저장하지 않고 `container` 하나만 저장한다.
- `app/common/dependencies.py`: FastAPI `Depends()` provider다. `Request`에서 `request.app.state.container`를 꺼낸 뒤 router에 필요한 service/usecase/session verifier를 반환한다.
- `app/core/domain`: Tempio 도메인의 모델과 핵심 서비스다. 외부 기술 이름(Postgres, MQTT, FastAPI)에 직접 기대지 않는 쪽을 목표로 한다.
- `app/core/application`: 특정 사용자/시스템 동작을 묶는 usecase 계층이다. 여러 도메인 서비스나 포트를 조합하는 orchestration을 둔다.
- `app/core/ports`: core가 외부 기능을 쓰기 위해 기대하는 인터페이스다. 예: 저장소, 메시지 발행자. 구현체가 아니라 "이런 기능이 필요하다"는 계약이다.
- `app/core/adapters/inbound`: 외부 입력을 앱 내부 호출로 바꾸는 어댑터다. FastAPI router, MQTT subscriber가 여기에 해당한다. 모든 JSON API는 `api_v1_router.py`를 통해 `/api/v1` 아래로 묶는다.
- `app/core/adapters/outbound`: 앱 내부 호출을 외부 기술 호출로 바꾸는 어댑터다. Postgres 저장소 구현, MQTT command publisher가 여기에 해당한다.
- `docs/api/backend-api-routing.md`: FastAPI router 파일명, APIRouter 인스턴스명, URL prefix, response envelope의 source of truth다.
- `docs/api/backend-api-responsibilities.md`: `/auth`, `/mobile`, `/dashboard`, `/devices` API가 각각 해야 할 일과 endpoint별 책임의 source of truth다.
- `compose.yaml`: 앱 내부 계층이 아니라 로컬 실행용 전체 런타임 스택 정의다. Docker Compose의 기본 탐색 파일로 레포 루트에 둔다.
- `infra/`: Compose가 참조하는 외부 인프라 설정 파일을 둔다. 현재는 Mosquitto broker 설정만 포함한다.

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

Docker Compose의 Postgres host port 기본값은 `5432`다. 로컬 직접 실행 기본값
`postgresql+psycopg://tempio:tempio@localhost:5432/tempio`와 맞추기 위한 설정이다.

## Cloudflare 터널
| 도메인 | 대상 | 용도 |
|--------|------|------|
| `api.yuumi.wiki` | localhost:8000 | FastAPI 서버 |
| `mqtt.yuumi.wiki` | localhost:9001 | Mosquitto WebSocket |

## 인증

API 인증은 `X-API-Key` 헤더 + `hmac.compare_digest` 검증 방식.

## 테스트 위치

테스트 코드는 루트의 `tests/`에 둔다. `app/` 안에는 제품 코드만 둔다.

권장 배치:
- `tests/unit/`: domain service, application/usecase 단위 테스트
- `tests/integration/`: Postgres repository, MQTT adapter, FastAPI route 통합 테스트
- `tests/conftest.py`: pytest fixture, FastAPI dependency override, test settings

헥사고날 기준으로 core 테스트는 fake/in-memory port 구현을 써서 외부 DB/MQTT 없이 돌리고,
adapter 테스트만 실제 Postgres/MQTT 또는 테스트 컨테이너에 붙인다.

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
- `.env`에 시크릿 포함 — 커밋 금지
- 펌웨어 레포: [T-Gates/tempio](https://github.com/T-Gates/tempio)

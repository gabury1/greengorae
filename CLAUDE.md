# tempio-server

그린고래 서버 — 매장 에어컨 온도 최적화 IoT 백엔드 (SOMA 17기).

## 레포 구조
```
tempio-server/
├── app/
│   ├── main.py          <- Composition root + lifespan DI
│   ├── common/          <- 앱 전역 지원 코드 (도메인 규칙이 아님)
│   │   ├── config.py    <- Settings (env prefix: TEMPIO_)
│   │   ├── constants.py <- MQTT topic 등 여러 모듈에서 공유하는 상수
│   │   ├── dependencies.py <- FastAPI Depends() provider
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

API 인증은 `X-API-Key` 헤더 + `hmac.compare_digest` 검증 방식.

## 작업 시 주의
- 환경변수 prefix는 `TEMPIO_` (`app/common/config.py`의 Settings 참조)
- 런타임 저장소는 `TEMPIO_DATABASE_URL`의 PostgreSQL을 사용한다.
- `.env`에 시크릿 포함 — 커밋 금지
- 펌웨어 레포: [T-Gates/tempio](https://github.com/T-Gates/tempio)

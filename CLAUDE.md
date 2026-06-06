# tempio-server

그린고래 서버 — 매장 에어컨 온도 최적화 IoT 백엔드 (SOMA 17기).

## 레포 구조
```
tempio-server/
├── main.py              <- Composition root + lifespan DI
├── config.py            <- Settings (env prefix: TEMPIO_)
├── constants.py         <- 공용 상수
├── dependencies.py      <- FastAPI Depends() providers
├── pyproject.toml       <- Python 3.12 + uv dependencies
├── alembic.ini          <- DB migration config
├── Dockerfile
├── domain/
│   ├── models.py        <- Pydantic models (HubReport, Command 등)
│   └── services.py      <- SensorService (비즈니스 로직)
├── ports/
│   ├── repository.py    <- SensorRepository ABC
│   └── message_broker.py <- CommandPublisher ABC
├── adapters/
│   ├── inbound/
│   │   ├── http_routes.py    <- FastAPI router (대시보드, API)
│   │   └── mqtt_subscriber.py <- MQTT report 수신
│   └── outbound/
│       ├── postgres_repo.py  <- PostgreSQL runtime repository
│       └── mqtt_publisher.py <- MQTT command 발행
├── migrations/          <- Alembic migrations
├── scripts/
│   └── db_schema_smoke.py <- DB schema smoke test
├── templates/
│   └── dashboard.html
└── infra/
    ├── docker-compose.yml    <- TimescaleDB Postgres + Mosquitto + FastAPI 서버
    └── mosquitto/config/
        └── mosquitto.conf    <- TCP 1883 + WebSocket 9001
```

## 아키텍처

헥사고날 아키텍처 (Ports & Adapters).

```
FastAPI ←─ MQTT ─→ Mosquitto 브로커 ←─ MQTT over WSS ─→ 허브(ESP32)
(RPi)                (RPi)         Cloudflare tunnel       (매장)
```

## 실행

```bash
# 직접 실행
uv run alembic upgrade head
uv run uvicorn main:app --host 0.0.0.0 --port 8000

# Docker Compose (Postgres + Mosquitto + 서버 함께)
cd infra && docker compose up -d
```

## Cloudflare 터널
| 도메인 | 대상 | 용도 |
|--------|------|------|
| `api.yuumi.wiki` | localhost:8000 | FastAPI 서버 |
| `mqtt.yuumi.wiki` | localhost:9001 | Mosquitto WebSocket |

## 인증

API 인증은 `X-API-Key` 헤더 + `hmac.compare_digest` 검증 방식.

## 작업 시 주의
- 환경변수 prefix는 `TEMPIO_` (config.py의 Settings 참조)
- 런타임 저장소는 `TEMPIO_DATABASE_URL`의 PostgreSQL을 사용한다.
- `.env`에 시크릿 포함 — 커밋 금지
- 펌웨어 레포: [T-Gates/tempio](https://github.com/T-Gates/tempio)

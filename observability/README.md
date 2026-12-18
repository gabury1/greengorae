# Observability 스택 (Loki + Grafana) — 로컬 검증용

앱(tempio-server)이 로그를 Loki로 직접 push하는 파이프라인을 **로컬(라즈베리파이 arm64)에서 end-to-end 스모크**하기 위한 별도 스택.

- **기존 tempio 스택(`compose.yaml`: postgres/mosquitto/server)과 완전 분리**된 별도 compose다. 서로 죽이지 않는다.
- 스토리지는 지금 **로컬 파일시스템**(TSDB). AWS 이식 때 S3로 교체 (맨 아래 참조).

| 서비스 | 이미지 | 호스트 포트 | 비고 |
|--------|--------|------------|------|
| Loki | `grafana/loki:3.5.1` | **3100** | 비어있음. 앱 push 엔드포인트 |
| Grafana | `grafana/grafana:11.6.1` | **3001** | 3000은 next-server(대시보드) 점유 → 3001 |

---

## 1. 띄우기 / 내리기

repo 루트(`tempio-server/`)에서 실행 (compose 내부 상대경로가 `./observability/...` 기준):

```bash
# 올리기
docker compose -f observability/compose.yaml up -d

# 상태·헬스
docker compose -f observability/compose.yaml ps

# 내리기 (볼륨 유지)
docker compose -f observability/compose.yaml down

# 내리고 볼륨까지 삭제 (로그 데이터 초기화)
docker compose -f observability/compose.yaml down -v
```

> ⚠ **기존 tempio 스택은 건드리지 말 것.** 위 명령은 전부 `-f observability/compose.yaml`을 붙여 observability 스택만 제어한다. `docker compose down`(파일 미지정)을 루트에서 그냥 치면 tempio 스택이 내려가니 주의.

헬스 확인:

```bash
curl -s http://localhost:3100/ready          # → "ready"
curl -s http://localhost:3001/api/health      # → {"database":"ok",...}
```

Grafana UI: <http://localhost:3001> (익명 Admin 접근 허용 / 로그인은 `admin`/`admin`).
대시보드: **Tempio > Tempio Observability** 폴더에 자동 프로비저닝됨.

---

## 2. 앱 연결법 (스모크)

앱의 Loki push는 **게이팅**돼 있다 (`app/common/logging/setup.py`):

```
Loki push 활성화 조건 = TEMPIO_LOKI_URL 설정  AND  TEMPIO_APP_ENV != "local"
```

즉 `TEMPIO_APP_ENV`가 기본값 `local`이면 URL을 줘도 push가 **안 나간다**. 스모크할 땐 반드시 env를 `local`이 아닌 값(예: `dev`)으로 띄운다.

### (A) 권장 — 앱을 `uv run`으로 직접 띄우기 (제일 간단)

컨테이너 네트워크를 안 섞어도 되고, `localhost:3100`으로 바로 붙는다.

```bash
# observability 스택이 떠 있는 상태에서, repo 루트에서:
TEMPIO_APP_ENV=dev \
TEMPIO_LOKI_URL=http://localhost:3100/loki/api/v1/push \
TEMPIO_SERVICE_NAME=tempio-server \
uv run <앱 기동 명령>   # 예: uv run uvicorn app.main:app  (실제 기동 명령은 Makefile/AGENTS.md 참조)
```

- 앱 기동 시 `db_schema_ready` 등 시스템 로그가, 제어 스케줄러가 돌면 `control_tick_complete`가,
  MQTT로 센서가 들어오면 `sensor_reading` / `mqtt_ack_received`가 Loki로 흘러간다.
- 라벨 5종: `service` / `level`(대문자: INFO·ERROR…) / `logger` / `env`(=`dev`) / `log_group`.

### (B) 앱도 컨테이너로 (기존 tempio 스택의 server가 loki에 붙게)

같은 도커 네트워크를 공유해야 한다. observability compose가 만드는 external 네트워크
`tempio-observability`를 앱 compose에서 참조:

```yaml
# (참고용 — 기존 compose.yaml은 이 작업에서 수정하지 않음)
services:
  server:
    networks: [default, tempio-observability]
    environment:
      TEMPIO_APP_ENV: dev
      TEMPIO_LOKI_URL: http://loki:3100/loki/api/v1/push   # 서비스 DNS: loki
networks:
  tempio-observability:
    external: true
```

### (C) 호스트 IP로 붙기 (네트워크 공유 없이)

```
TEMPIO_LOKI_URL=http://<LOKI_HOST_IP>:3100/loki/api/v1/push
```

(이 파이의 현재 IP는 `<LOKI_HOST_IP>` — 바뀔 수 있으니 `hostname -I`로 확인.)

---

## 3. 스모크 절차

1. `docker compose -f observability/compose.yaml up -d` → `/ready`, `/api/health` 200 확인.
2. 위 (A)로 앱을 `TEMPIO_APP_ENV=dev`로 띄운다.
3. 로그가 나가는지 즉시 확인 — Loki에 직접 쿼리:
   ```bash
   # 최근 5분간 우리 서비스 로그가 하나라도 있나
   curl -s -G 'http://localhost:3100/loki/api/v1/query_range' \
     --data-urlencode 'query={service="tempio-server"}' \
     --data-urlencode "start=$(date -d '5 min ago' +%s)000000000" \
     --data-urlencode "end=$(date +%s)000000000" | head -c 400

   # 존재하는 라벨 값 확인
   curl -s 'http://localhost:3100/loki/api/v1/labels'
   curl -s 'http://localhost:3100/loki/api/v1/label/log_group/values'
   ```
4. Grafana(<http://localhost:3001>) → **Tempio Observability** 대시보드에서 패널이 채워지는지 본다.
5. 끝나면 `docker compose -f observability/compose.yaml down`.

---

## 4. 대시보드 패널 (LogQL)

`level` 스트림 라벨은 파이썬 `levelname`이라 **대문자**(`ERROR`, `INFO`). 이벤트/필드는 `| json` 후 사용.

| # | 패널 | LogQL |
|---|------|-------|
| 1 | 에러율 (error/5m) | `sum(count_over_time({service="tempio-server", level="ERROR"} [5m]))` |
| 2 | 제어 사이클 rate | `sum(rate({log_group="control"} \| json \| event="control_tick_complete" [5m]))` |
| 3 | 센서 수신율 rate | `sum(rate({log_group="telemetry"} \| json \| event="sensor_reading" [5m]))` |
| 4 | MQTT ACK rate | `sum(rate({log_group="control"} \| json \| event="mqtt_ack_received" [5m]))` |
| 5 | 최근 에러 로그 | `{service="tempio-server", level="ERROR"} \| json` |
| 6 | 크리티컬 이벤트 | `{level="ERROR"} \| json \| event=~"mqtt_startup_failed\|db_schema_check_failed\|control_loop_failed\|control_ir_send_failed\|mqtt_publish_failed"` |

> 로그 엔트리 구조: 최상위 envelope(`timestamp/level/logger/service/env/log_group/event/message/request_id/schema_version/exc_info/payload`)이고,
> 도메인 값은 `payload` 하위. `| json`으로 파싱하면 중첩 payload는 `payload_<키>`로 평탄화된다 (예: `payload_store_id`).

---

## 5. AWS 이식 시 바꿀 것

`loki/loki-config.yaml`에 이식 지점을 주석으로 박아뒀다. 핵심:

1. **스토리지 → S3**: `common.storage.filesystem` 블록을 `common.storage.s3`(bucketnames/region/…)로 교체.
2. **스키마 object_store**: `schema_config.configs[].object_store: filesystem → s3` (schema v13·index는 그대로).
3. **compactor `delete_request_store`**: `filesystem → s3`.
4. **retention**: 이미 30일(`retention_period: 720h`) + `retention_enabled: true`. 그대로 유지.
5. **멀티테넌시(선택)**: 여러 테넌트/보안이 필요하면 `auth_enabled: true` + push/query에 `X-Scope-OrgID` 헤더, Grafana 데이터소스 `jsonData.httpHeaderName1`.
6. **Grafana**: 익명 Admin 접근(`GF_AUTH_ANONYMOUS_*`)은 로컬 전용 — 운영에선 끄고 실제 계정/OAuth로.
7. **앱 env**: 운영은 `TEMPIO_APP_ENV=prod` + 실제 `TEMPIO_LOKI_URL`(내부망 Loki 주소).

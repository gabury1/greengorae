# Mobile API Implementation Plan

작성일: 2026-06-07
상태: 문서 확정 단계. 구현은 이후 `/goal`에서 진행한다.

## 결론

현재 mobile API 구현에서 남은 핵심은 아래 3개다.

```text
PUT /api/v1/mobile/settings/business-hours
GET /api/v1/mobile/recent-events
GET /api/v1/mobile/home
```

구현 순서는 `business-hours -> recent-events -> home`으로 간다. 이유는 business hours는 단일 JSONB 저장/검증 문제라 가장 작고, recent events는 user-facing projection 규칙을 먼저 고정해야 하며, home은 여러 데이터를 합치는 aggregate라 마지막에 하는 편이 테스트와 디버깅이 쉽다.

이 문서는 구현자가 `/goal`에서 바로 TDD로 들어갈 수 있게 endpoint 계약, DB 출처, edge case, 테스트 기준을 고정한다.

태스크별 목표/완료 기준과 auth/dashboard/device 태스크 경계는 `docs/api/mobile-api-task-plan.md`를 따른다.

## 고정 전제

- 모든 mobile endpoint는 `/api/v1/mobile/*` 아래에 둔다.
- 모든 성공 응답은 `{"status": 200, "data": ..., "message": null}` envelope을 사용한다.
- Mobile router는 auth 구현이 제공하는 `CurrentSession(member_id, store_id, store_role)`만 입력으로 받는다.
- Mobile API는 raw command id, raw ACK payload, 내부 reasoning 전문, 운영자용 디버그 필드를 노출하지 않는다.
- Request/Response DTO는 `app/core/adapters/inbound/dto/mobile_request.py`, `app/core/adapters/inbound/dto/mobile_response.py`에 둔다.
- Router 파일은 `app/core/adapters/inbound/mobile_router.py`, APIRouter 인스턴스명은 `mobile_router`를 유지한다.
- 구현할 때마다 `기능 분석 -> edge/basic test 작성 -> RED 확인 -> 구현 -> GREEN 검증` 순서를 지킨다.

## 현재 구현 상태

| Endpoint | 상태 | 비고 |
| --- | --- | --- |
| `GET /api/v1/mobile/home` | skeleton | 문서 확정 후 구현 |
| `POST /api/v1/mobile/feedback` | 구현됨 | `hot`, `cold`, `pause`만 허용 |
| `GET /api/v1/mobile/recent-events` | skeleton | 문서 확정 후 구현 |
| `GET /api/v1/mobile/settings` | 구현됨 | `control_policies`, `stores.business_hours` 조회 |
| `PUT /api/v1/mobile/settings/temperature-range` | 구현됨 | `16.0 <= min_c <= max_c <= 30.0` |
| `PUT /api/v1/mobile/settings/business-hours` | skeleton | 문서 확정 후 구현 |

## 1. Business Hours

### Endpoint

```http
PUT /api/v1/mobile/settings/business-hours
Authorization: Bearer <access_token>
Content-Type: application/json
```

### Request

```json
{
  "weekly": {
    "mon": { "open": "09:00", "close": "22:00" },
    "tue": { "open": "09:00", "close": "22:00" },
    "wed": { "open": "09:00", "close": "22:00" },
    "thu": { "open": "09:00", "close": "22:00" },
    "fri": { "open": "09:00", "close": "23:00" },
    "sat": { "open": "10:00", "close": "24:00" },
    "sun": null
  },
  "overrides": [
    { "date": "2026-09-24", "closed": true, "reason": "holiday" },
    { "date": "2026-09-25", "open": "12:00", "close": "18:00" }
  ]
}
```

### Response data

```json
{
  "business_hours": {
    "weekly": {
      "mon": { "open": "09:00", "close": "22:00" },
      "tue": { "open": "09:00", "close": "22:00" },
      "wed": { "open": "09:00", "close": "22:00" },
      "thu": { "open": "09:00", "close": "22:00" },
      "fri": { "open": "09:00", "close": "23:00" },
      "sat": { "open": "10:00", "close": "24:00" },
      "sun": null
    },
    "overrides": [
      { "date": "2026-09-24", "closed": true, "reason": "holiday" },
      { "date": "2026-09-25", "open": "12:00", "close": "18:00" }
    ]
  },
  "message": "다음 자동제어 판단부터 반영됩니다"
}
```

### 저장 위치

- `stores.business_hours` JSONB에 normalized object를 저장한다.
- 별도 history table은 MVP 범위에 없다.
- 영업시간 변경 이벤트를 recent events에 노출하려면 이후 `settings update history` 또는 event table을 추가한다. 현재 MVP에서는 저장 이력이 없으므로 recent events에 settings update event를 만들지 않는다.

### Validation

`weekly`:

- `mon`, `tue`, `wed`, `thu`, `fri`, `sat`, `sun` 7개 key가 모두 있어야 한다.
- 요일 key 외 추가 key는 허용하지 않는다.
- 휴무일은 `null`로 받는다.
- `{ "open": null, "close": null }`도 받을 수 있지만 저장 시 `null`로 normalize한다.
- 영업일은 `open`, `close`가 모두 있어야 한다.
- `open`만 있거나 `close`만 있으면 400을 반환한다.
- 시간 형식은 `HH:MM`이다.
- `00:00`부터 `24:00`까지 허용한다.
- `24:00`은 `close`에만 허용한다. `open: "24:00"`은 invalid다.
- 분은 `00`부터 `59`까지만 허용한다.
- `open < close`여야 한다.
- 자정 넘김 영업시간, 예를 들어 `22:00 -> 02:00`, 은 MVP에서 지원하지 않는다.
- 24시간 운영만 지원한다. 표현은 `{ "open": "00:00", "close": "24:00" }`로 고정한다.

`overrides`:

- `date`는 ISO date 문자열이다.
- `closed: true`이면 `open`, `close`는 없거나 null이어야 한다.
- 특별 영업시간 override는 `closed`가 없거나 `false`이고, `open`, `close`가 모두 있어야 한다.
- override 시간 검증은 weekly와 동일하다.
- 같은 `date`가 중복되면 400을 반환한다.
- 저장 시 `date` 오름차순으로 정렬한다.
- MVP에 포함한다. 모바일에서는 특정일 휴무/특별 영업시간 편집으로 노출한다.

### Error cases

- 인증 실패 또는 membership 없음: auth dependency가 처리한다.
- store가 없거나 active store가 아니면 mobile settings not found 계열 에러를 반환한다.
- JSON shape이 DTO와 맞지 않으면 FastAPI/Pydantic validation error를 반환한다.
- 비즈니스 검증 실패는 mobile business-hours validation error로 반환한다.

### Tests to write first

1. 정상 weekly + closed override를 저장하면 normalized response를 반환한다.
2. `weekly`에 요일 하나가 빠지면 실패한다.
3. 추가 요일 key가 있으면 실패한다.
4. 영업일에 `open`만 있으면 실패한다.
5. 휴무일 `{ "open": null, "close": null }`은 `null`로 normalize된다.
6. `open: "24:00"`은 실패한다.
7. `close: "24:00"`은 성공한다.
8. `open >= close`이면 실패한다.
9. 중복 override date는 실패한다.
10. store가 없으면 not found 에러를 반환한다.

## 2. Recent Events

### Endpoint

```http
GET /api/v1/mobile/recent-events?limit=20&cursor=<cursor>
Authorization: Bearer <access_token>
```

### Query

| Name | Default | Max | Notes |
| --- | --- | --- | --- |
| `limit` | `20` | `50` | 1보다 작거나 50보다 크면 validation error |
| `cursor` | `null` | - | 서버가 발급한 cursor만 허용 |

### Response data

```json
{
  "items": [
    {
      "id": "device_commands:018ff6f2-7b4a-7000-8d84-54c93f5b8a66",
      "event_type": "automation_applied",
      "created_at": "2026-06-02T19:42:00+09:00",
      "location": "1번 에어컨",
      "action": "자동제어가 냉방 25도로 설정",
      "status": "applied",
      "title": "자동제어 설정이 적용됐습니다",
      "body": "자동제어가 냉방 온도를 25도로 설정했습니다.",
      "detail_rows": [
        { "label": "발생 시각", "value": "2026-06-02T19:42:00+09:00" },
        { "label": "대상", "value": "1번 에어컨" },
        { "label": "동작", "value": "냉방 설정" },
        { "label": "설정 온도", "value": "25도" },
        { "label": "상태", "value": "적용 완료" }
      ]
    }
  ],
  "next_cursor": null
}
```

### Internal source model

앱 응답에는 `source_type`, `source_id`를 노출하지 않는다. 서버 내부에서만 stable id와 cursor를 만들 때 사용한다.

```text
InternalRecentEvent
- source_type
- source_id
- created_at
- event_type
- location
- action
- status
- title
- body
- detail_rows
```

Stable id:

```text
{source_type}:{source_id}
```

Cursor:

```text
base64url(json({"created_at": "...", "source_type": "...", "source_id": "..."}))
```

정렬:

```text
created_at desc, source_type asc, source_id asc
```

### Event source scope

MVP에서 recent events source는 다음만 사용한다.

- `comfort_feedback`: 더워요/추워요/자동제어 중지 요청이 시스템에 반영된 결과
- `device_commands`: 실제 장치 명령이 적용 완료된 결과
- settings update event: 목표 온도 범위가 몇 도로 설정됐는지 보여주는 이벤트

`control_decisions`는 앱 recent events에 직접 노출하지 않는다. 자동제어 판단은 내부 판단 로그이고, 앱에는 실제 장치 명령 결과나 설정 변경 결과만 보여준다.

### User-facing status

앱에는 내부 MQTT command 상태인 `PENDING`, `SENT`, `EXPIRED`를 그대로 노출하지 않는다.

| Status | Label | 쓰는 경우 |
| --- | --- | --- |
| `reflected` | 요청 반영 | 더워요/추워요/자동제어 중지 요청 |
| `configured` | 설정 변경 | 목표 온도 범위 변경 |
| `applied` | 적용 완료 | 장치 명령 ACK 수신 |

`FAILED`를 앱에 "적용 실패"로 보여줄지는 다음 결정에서 확정한다. MVP 문서에서는 우선 raw 실패 사유나 만료 상태를 노출하지 않는다.

### Event projection rules

#### `comfort_feedback`

| DB value | Event type | Status | Action |
| --- | --- | --- | --- |
| `TOO_HOT` | `comfort_feedback_reflected` | `reflected` | `더워요 요청 반영` |
| `TOO_COLD` | `comfort_feedback_reflected` | `reflected` | `추워요 요청 반영` |
| `PAUSE_AUTOMATION` | `automation_pause_reflected` | `reflected` | `자동제어 중지 요청 반영` |

Notes:

- `created_at`은 `comfort_feedback.created_at`을 쓴다.
- `location`은 null이다. 피드백은 매장 단위 quick action이고 특정 에어컨/센서에 직접 연결하지 않는다.
- `body`는 요청이 시스템에 반영됐다는 표현으로 둔다. 단, 실제 에어컨 명령이 이미 적용됐다는 뜻으로 과장하지 않는다.

#### `device_commands`

| DB condition | Event type | Status | Action |
| --- | --- | --- | --- |
| `status = ACKED` and `command_type = IR_SEND` | `automation_applied` | `applied` | payload에서 설정 종류와 설정 온도 생성 |

Notes:

- `created_at`은 `acked_at`을 우선 사용한다.
- `location`은 `aircons.install_location`, `aircons.name`, `nodes.name` 순서로 선택하고 없으면 null이다.
- `member_id`, raw command payload, raw ACK payload, failure 내부 전문은 노출하지 않는다.
- `decision_id`가 있으면 자동제어 이벤트로 표현한다.
- `decision_id`가 없고 dashboard/manual command source로 판단되면 운영자 조치 이벤트로 표현한다.
- `PENDING`, `SENT`, `EXPIRED`는 내부 명령 처리 상태이므로 앱 recent events에 노출하지 않는다.
- `IR_SEND` payload에 `temp`가 있으면 `action`, `body`, `detail_rows`에 몇 도로 설정했는지 포함한다.

#### settings update event

목표 온도 범위 변경은 recent events에 노출한다.

예:

```json
{
  "event_type": "target_temperature_updated",
  "location": null,
  "action": "목표 온도 24~27도로 설정",
  "status": "configured",
  "title": "목표 온도가 변경됐습니다",
  "body": "목표 온도 범위가 24~27도로 설정됐습니다."
}
```

현재 `control_policies`는 현재 설정값만 안정적으로 보관하고, 여러 번의 설정 변경 이력을 보존하는 테이블은 없다. 따라서 정확한 recent events 이력을 만들려면 temperature-range update usecase가 설정 변경 이벤트를 별도 저장해야 한다.

`stores.business_hours` 변경은 이번 recent-events 결정 범위에 포함하지 않는다. 필요하면 business-hours 변경 이벤트를 별도 확정한다.

### Tests to write first

1. feedback `TOO_HOT` row가 `comfort_feedback_reflected`와 `status: "reflected"`로 projection된다.
2. feedback `PAUSE_AUTOMATION` row가 `automation_pause_reflected`와 `status: "reflected"`로 projection된다.
3. `device_commands.ACKED` row가 `status: "applied"`로 projection되고 설정 온도를 포함한다.
4. 목표 온도 변경 이벤트가 `status: "configured"`와 "목표 온도 24~27도로 설정" 문구로 projection된다.
5. `PENDING`, `SENT`, `EXPIRED` command row는 앱 recent events에 노출하지 않는다.
6. raw command payload, raw ACK, `source_type`, `source_id`는 response에 없다.
7. `limit` default는 20이다.
8. `limit > 50`은 실패한다.
9. cursor가 있으면 이전 page만 반환한다.
10. created_at이 같은 row도 stable sort로 순서가 흔들리지 않는다.
11. `control_decisions`는 직접 recent event로 노출하지 않는다.

## 3. Home

### Endpoint

```http
GET /api/v1/mobile/home
Authorization: Bearer <access_token>
```

### Response data

```json
{
  "store": {
    "id": "uuid",
    "name": "A PC방"
  },
  "automation": {
    "status": "running",
    "label": "자동제어 중",
    "pause_reflected_at": null
  },
  "sensor_status": {
    "temperature_c": 25.1,
    "humidity_percent": 48.0,
    "last_sensor_seen_at": "2026-06-02T20:10:00+09:00"
  },
  "comfort": {
    "status": "comfortable",
    "message": "쾌적함을 유지하며 운영 중입니다"
  },
  "control": {
    "last_applied_at": "2026-06-02T19:42:00+09:00"
  },
  "freshness": {
    "status": "fresh",
    "last_sensor_seen_at": "2026-06-02T20:10:00+09:00",
    "server_time": "2026-06-02T20:15:00+09:00",
    "message": null
  },
  "savings_estimate": {
    "period": "today",
    "estimated_kwh": 2.1,
    "avoided_runtime_min": 20,
    "rated_power_kw": 3.2,
    "ac_count": 2,
    "confidence": "low",
    "method": "control_log_based",
    "basis": "자동제어 전 같은 시간대 기준 대비",
    "is_metered": false
  },
  "quick_alert": null,
  "server_time": "2026-06-02T20:15:00+09:00"
}
```

### Data sources

- `stores`: 매장 id/name/status/business_hours
- `memberships`: 접근 가능한 active store 확인
- `control_policies`: active store default policy
- `aircons`: AC count, location fallback
- `nodes`: sensor/IR node 연결
- `sensor_readings`: 최신 온도/습도
- `device_commands`: 최근 성공 제어, 절감 추정 보조
- `comfort_feedback`: 최근 `pause` 반영 상태

### Automation status

| Status | Meaning |
| --- | --- |
| `running` | active policy가 있고 자동제어가 활성 상태 |
| `paused` | `pause` 요청이 Home 상태에 반영된 상태 |
| `inactive` | active policy가 없거나 store/policy status가 inactive |
| `unknown` | 필요한 데이터가 부족해 판단할 수 없음 |

MVP에서 `paused`는 "자동제어 중지 요청이 반영됨"을 의미한다. 실제 제어 엔진이 영구적으로 정지했다는 뜻으로 과장하지 않는다.

### Sensor freshness

| Status | Rule |
| --- | --- |
| `fresh` | latest sensor reading이 server time 기준 5분 이내 |
| `delayed` | 5분 초과 15분 이내 |
| `stale` | 15분 초과 |
| `no_data` | sensor reading이 없음 |

`offline`은 앱이 API에 도달하지 못한 클라이언트 네트워크 상태이므로 API response 값으로 사용하지 않는다.

### Comfort

`comfort.status`는 최신 실내 온도와 active control policy의 목표 온도 범위로 계산한다.

| Status | Rule |
| --- | --- |
| `comfortable` | 최신 온도가 policy `min_c..max_c` 범위 안 |
| `warm` | 최신 온도가 `max_c` 초과 |
| `cold` | 최신 온도가 `min_c` 미만 |
| `unknown` | 최신 온도 또는 active policy가 없음 |

습도는 Home에 표시하지만 MVP comfort 계산에는 사용하지 않는다.

### Control

`control.last_applied_at`은 최신 `device_commands.status = ACKED` 시각을 사용한다. 우선순위는 `acked_at`, `created_at` 순서다.

### Savings estimate

MVP에서는 전력량계 실측이 없으므로 절감 수치를 확정값처럼 표현하지 않는다.

```text
estimated_kwh = avoided_runtime_min / 60 * rated_power_kw * ac_count
```

Rules:

- `is_metered`는 항상 `false`다.
- 계산 근거가 부족하면 `estimated_kwh = null`, `avoided_runtime_min = null`, `confidence = "insufficient_data"`로 반환한다.
- `rated_power_kw`는 현재 DB에 신뢰 가능한 장비별 정격 전력이 없으면 null로 둔다.
- 충분한 command/decision 근거가 생기기 전에는 `method = "insufficient_data"`를 쓴다.
- 숫자를 내려줄 때도 `confidence`는 기본 `low`다.

### Quick alert

`quick_alert`는 Home에 보여줄 가장 중요한 알림 하나만 반환한다. 알림이 없으면 null이다.

Response shape:

```json
{
  "level": "warning",
  "title": "센서 수신이 지연되고 있습니다",
  "message": "마지막 센서 수신이 18분 전입니다."
}
```

우선순위:

1. `freshness.status = no_data`
2. `freshness.status = stale`
3. `automation.status = paused`
4. `comfort.status = warm`
5. `comfort.status = cold`

### Tests to write first

1. store, policy, fresh sensor가 있으면 `running`, `fresh`, `comfortable`을 반환한다.
2. sensor가 없으면 `sensor_status` 값은 null이고 freshness는 `no_data`다.
3. 최신 센서가 15분 초과면 freshness는 `stale`이고 quick alert가 있다.
4. 온도가 max보다 높으면 `comfort.status`는 `warm`이다.
5. 온도가 min보다 낮으면 `comfort.status`는 `cold`다.
6. active policy가 없으면 automation은 `inactive` 또는 `unknown`이고 comfort는 `unknown`이다.
7. 최근 `PAUSE_AUTOMATION` feedback이 반영됐으면 automation은 `paused`다.
8. 절감 근거가 부족하면 `estimated_kwh = null`, `confidence = "insufficient_data"`, `is_metered = false`다.
9. 여러 alert 후보가 있으면 우선순위가 가장 높은 하나만 반환한다.
10. raw sensor log list, raw command payload, internal reasoning은 response에 없다.

## `/goal` implementation checklist

다음 구현 세션에서는 아래 순서로 진행한다.

1. `PUT /mobile/settings/business-hours`
   - 기능 분석 작성
   - unit test로 validator/usecase RED 확인
   - router test로 envelope/validation RED 확인
   - 구현
   - targeted pytest GREEN 확인
2. `GET /mobile/recent-events`
   - projection rule unit test RED 확인
   - cursor/limit test RED 확인
   - repository projection 구현
   - targeted pytest GREEN 확인
3. `GET /mobile/home`
   - aggregate rule unit test RED 확인
   - no-data/stale/policy edge test RED 확인
   - repository aggregate 구현
   - targeted pytest GREEN 확인

전체 확인 명령은 현재 환경 기준 다음을 사용한다.

```bash
PYTHONPATH=. uv run --with pytest --with httpx2 python -m pytest -q
uv run python -m compileall -q app migrations scripts
```

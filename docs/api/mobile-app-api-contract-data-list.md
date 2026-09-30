# TG-70 Mobile App API Contract and Data List

작성일: 2026-06-07
대상: 매장 사용자용 모바일 앱
상태: Backend implementation input

## 결론

매장용 앱은 백엔드의 디바이스 API가 아니라 `/api/v1/auth/*`와 `/api/v1/mobile/*` API만 호출한다.

현재 백엔드에 구현된 디바이스 확인 API는 `/api/v1/devices/reports`, `/api/v1/devices/hubs/{hub_id}/command`, `/api/v1/devices/hubs/{hub_id}/status`, `/api/v1/devices/hubs/{hub_id}/commands`, `/api/v1/devices/hubs/{hub_id}/test` 중심이다. 이는 MQTT/Postgres E2E 확인용 API이고, TG-70의 매장용 앱 계약은 아직 구현되지 않았다.

따라서 다음 구현 단계는 아래 API를 만들고, `docs/database/web-app-db-design.md`의 16개 테이블에서 앱 응답을 조립하는 것이다.

## 기준 문서

- Backend router 기준: `docs/api/backend-api-routing.md`
- Mobile API 구현 기준: `docs/api/mobile-api-implementation-plan.md`
- Mobile app 상세 계약: `../mobile-app/docs/api-contract.md`
- Mobile app 화면별 데이터 요구사항: `../mobile-app/docs/mvp-frontend-db-api-spec.md`
- Backend DB 설계: `docs/database/web-app-db-design.md`
- Backend 현재 라우트: `app/core/adapters/inbound/device_router.py`
- Backend 현재 응답 helper: `app/common/response.py`

## 공통 계약

### Base paths

```text
/api/v1/auth
/api/v1/mobile
```

### Auth

인증이 필요한 요청은 다음 header를 사용한다.

```http
Authorization: Bearer <access_token>
Content-Type: application/json
```

인증 예외:

- `POST /api/v1/auth/social-login`
- `POST /api/v1/auth/join-store`
- `POST /api/v1/auth/refresh`

`GET /api/v1/auth/me`는 access token 확인용 API이므로 bearer 인증이 필요하다.

### Response envelope

백엔드 현재 helper 기준 성공 응답은 숫자 status envelope이다.

```json
{
  "status": 200,
  "data": {},
  "message": null
}
```

모바일 앱 레포의 기존 draft는 `status: "success"` / `error` shape을 사용하지만 오래된 문서다. 이 백엔드 레포 기준으로는 `app/common/response.py`의 숫자 status envelope을 source of truth로 둔다.

### Time

- 모든 시각은 ISO 8601 문자열로 내려준다.
- 서버 저장은 timezone-aware timestamp를 사용한다.
- 앱 표시 기본 시간대는 `Asia/Seoul`이다.

## Required APIs

### Auth

#### POST `/api/v1/auth/social-login`

소셜 provider credential을 앱 세션으로 교환한다. 별도 signup/login을 두지 않고 이 endpoint 하나가 OAuth identity 기준 login-or-create를 처리한다.

`members.oauth_provider + oauth_subject`가 이미 있으면 기존 member login으로 처리하고, 없으면 신규 member record를 생성한다. active membership이 있으면 access/refresh token을 발급하고, 없으면 store invite code 입력에 쓸 `join_store_token`을 반환한다. `join_store_token`의 TTL은 10분이다.

Request:

```json
{
  "provider": "google",
  "credential_type": "id_token",
  "credential": "<Google ID token>",
  "raw_nonce": null
}
```

Provider별 MVP 입력:

| provider | credential_type | credential | raw_nonce | provider_client_id |
| --- | --- | --- | --- | --- |
| `google` | `id_token` | Google ID token | `null` | optional |
| `apple` | `authorization_code` | Apple authorization code | required | required: iOS bundle id |
| `kakao` | `access_token` | Kakao access token | `null` | optional |

Google mobile-app은 `account.authentication.idToken` 값을 `credential`로 보낸다. `authorizeServer()`를 호출하지 않으며, 백엔드는 Google code credential 교환을 하지 않는다.

Apple은 iOS only provider로 다룬다. iOS 앱은 Apple `id_token` audience 검증을 위해 `provider_client_id`에 iOS bundle id를 반드시 보낸다. 백엔드는 요청의 `provider_client_id`가 설정된 iOS Apple client id 후보 중 하나인지 먼저 확인한 뒤 해당 client id로만 검증한다. Android active provider는 Google/Kakao만 둔다.

`provider_token` 구계약은 더 이상 성공 경로로 지원하지 않는다. Provider credential, authorization code, access token, id token, raw nonce 원문은 DB나 로그에 남기지 않는다.

Response data:

```json
{
  "member_id": "uuid",
  "store_id": "uuid-or-null",
  "store_role": "owner-or-null",
  "membership_status": "active-or-none",
  "requires_store_invite": false,
  "join_store_token": "token-or-null",
  "access_token": "token-or-null",
  "refresh_token": "token-or-null"
}
```

Data source:

- `members`
- `memberships`
- `refresh_tokens`

#### POST `/api/v1/auth/join-store`

소셜 로그인은 되었지만 active membership이 없는 사용자를 초대 코드로 매장에 연결한다.

Request:

```json
{
  "join_store_token": "temporary_join_store_token",
  "invite_code": "K7M4-92QD"
}
```

Response data:

```json
{
  "member_id": "uuid",
  "store_id": "uuid",
  "store_role": "owner",
  "membership_status": "active",
  "access_token": "token",
  "refresh_token": "token"
}
```

Data source:

- `store_invitations`
- `memberships`
- `refresh_tokens`

#### POST `/api/v1/auth/refresh`

Refresh token으로 새 access token을 발급한다.

Request:

```json
{
  "refresh_token": "token"
}
```

Response data:

```json
{
  "access_token": "new_access_token",
  "refresh_token": "new_refresh_token"
}
```

Data source:

- `refresh_tokens`

#### POST `/api/v1/auth/logout`

Refresh token을 revoke한다. 앱은 서버 실패와 무관하게 local secure storage를 정리한다.

Request:

```json
{
  "refresh_token": "token"
}
```

Response data:

```json
{
  "logged_out": true
}
```

Data source:

- `refresh_tokens`

#### GET `/api/v1/auth/me`

현재 access token 기준의 member와 active store membership context를 확인한다. 앱 시작, 토큰 복원, 화면 진입 전 세션 확인에 사용한다.

Response data:

```json
{
  "member": {
    "id": "uuid",
    "email": "user@example.com",
    "display_name": "홍길동",
    "provider": "kakao"
  },
  "store": {
    "id": "uuid",
    "name": "A PC방"
  },
  "membership": {
    "role": "owner",
    "status": "active"
  }
}
```

Data source:

- `members`
- `stores`
- `memberships`

### Home

#### GET `/api/v1/mobile/home`

Home 탭 렌더링에 필요한 현재 매장 상태를 한 번에 반환한다. 앱은 Home에서 온도와 습도만 고정 표시한다. CO2, 조도, raw sensor log는 Home 응답에 포함하지 않는다.

Response data:

```json
{
  "store": {
    "id": "uuid",
    "name": "A PC방"
  },
  "automation": {
    "status": "running",
    "label": "자동제어 중"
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
  "zones": [
    {
      "id": "uuid",
      "name": "1층 홀",
      "temperature_c": 25.0,
      "humidity_percent": 47.0,
      "co2_ppm": null,
      "comfort_status": "comfortable",
      "automation_status": "running",
      "last_sensor_seen_at": "2026-06-02T20:10:00+09:00"
    }
  ],
  "server_time": "2026-06-02T20:15:00+09:00"
}
```

Zones (TG-193):

- 매장 ACTIVE 에어컨별 최신 센서 스냅샷 배열. zone 귀속은 `nodes.aircon_id` 페어링(SENSOR_NODE) 기준.
- **stale 컷: 마지막 수신(`last_sensor_seen_at`)이 10분 이상 지난 zone은 `temperature_c`/`humidity_percent`를 null로 반환한다.** 끊긴 에어컨의 과거 리딩을 현재 값처럼 위장하지 않는다(앱은 null을 `--`로 표시). null이면 `comfort_status`는 `unknown`. `last_sensor_seen_at`은 사실이므로 stale이어도 그대로 반환한다.
- `sensor_status`(헤드라인 대표 온도/습도)는 stale이 아닌 zone 중 가장 최근 수신 zone의 값 — zone 타일과 항상 일치. 전 zone이 stale/리딩 없음이면 null.
- `comfort_status`는 매장 대표 정책(target range) 기준, `automation_status`는 매장 대표 값 공유(v1). `co2_ppm`은 v1 미지원으로 항상 null.

Data source:

- `stores`
- `memberships`
- `aircons`
- `nodes`
- `sensor_readings`
- `control_policies`
- `device_commands`

Freshness:

| status | 기준 |
| --- | --- |
| `fresh` | 마지막 센서 수신 5분 이내 |
| `delayed` | 5분 초과 15분 이내 |
| `stale` | 15분 초과 |
| `no_data` | 센서값 없음 |

`offline`은 앱 네트워크 상태라 API 응답 값으로 사용하지 않는다.

Comfort:

`comfort.status`는 최신 실내 온도와 active control policy의 목표 온도 범위로 계산한다.

| status | 기준 |
| --- | --- |
| `comfortable` | `min_c <= temperature_c <= max_c` |
| `warm` | `temperature_c > max_c` |
| `cold` | `temperature_c < min_c` |
| `unknown` | 최신 온도 또는 active policy 없음 |

습도는 Home에 표시하지만 MVP comfort 계산에는 사용하지 않는다.

Quick alert:

`quick_alert`는 Home에 보여줄 가장 중요한 알림 하나만 반환한다. 알림이 없으면 null이다.

우선순위:

1. `freshness.status = no_data`
2. `freshness.status = stale`
3. `comfort.status = warm`
4. `comfort.status = cold`

Savings:

```text
estimated_kwh = avoided_runtime_min / 60 * rated_power_kw * ac_count
```

전력량계가 없으므로 `is_metered`는 `false`이고, `confidence`는 기본적으로 `low` 또는 `insufficient_data`다.

### Feedback

#### POST `/api/v1/mobile/feedback`

매장 사용자의 quick feedback을 저장하고, 존을 달고 오면 그 존의 시간표를 한 걸음 민다. mobile quick action은 `down`, `up` 두 가지만 받는다. 즉시 AC command를 발행하지 않는다.

Request:

```json
{
  "type": "down",
  "zone_id": "uuid",
  "hold_minutes": 30
}
```

feedback request는 quick action 타입(`type`, 필수)과 선택값 `zone_id`·`hold_minutes`만 받는다. 그 밖의 칸이 오면 422다(`extra="forbid"`). 클라이언트가 보낸 온도/습도나 메시지는 저장하지 않는다. `zone_id`는 optional이고, 없으면 존 없이 접수되며 시간표는 건드리지 않는다(이때 `hold_minutes`도 쓰이지 않는다).

`hold_minutes`는 누른 시각부터 몇 분만 조정할지다. optional이고, 5 이상 120 이하의 5분 단위 정수다.

- 안 보내면 지금까지처럼 누른 시각부터 그 요일 끝까지(첫 규칙 전환점이나 자동제어 중지 전환점 앞까지) 시간표를 민다. 이 칸을 모르는 구버전 앱이 그대로 동작하는 길이다.
- 보내면 그 N분 구간만 **매주 시간표에 남는다** — 같은 요일 다음 주에도 그 구간은 ±1도다. 누른 시각에 전환점을 세우거나 고치고, 그 N분 안의 설정 온도 전환점은 같은 폭으로 민다. 끄기 전환점은 건너뛰고 계속 밀며, 규칙 전환점이나 자동제어 중지(`MANUAL`) 전환점을 만나면 거기서 멈춘다.
- N분 뒤에는 **원래 값으로 돌아가는 전환점**이 선다. 값은 조정 전 시간표에서 그 시각에 유효하던 온도다. 다만 그 시각에 이미 전환점이 있으면(그것이 곧 복귀라 새로 세우지 않고 그것도 밀지 않는다), 그 시각의 원래 값이 꺼짐이면(이미 꺼지는 자리다), 규칙 전환점에서 멈췄으면(그 뒤는 규칙이 맡는다), 자동제어 중지 전환점에서 멈췄으면(그 구간에는 아무것도 쏘지 않는다) 세우지 않는다.
- 누른 시각 + N분이 그 요일 24:00 이상이면 "그 요일 끝까지"와 같아 안 보냈을 때와 똑같이 동작한다 — 복귀 전환점이 없다.
- 창 안에서 다시 누르면 두 창이 겹친 구간은 두 걸음이 쌓인다. 예: 화 14:00 24도에서 `up`·60분, 쿨다운 뒤 14:10 `up`·60분 → 14:00 25 · 14:10 26 · 14:40 25(원래 23) · 15:00 24 · 15:10 23.

422 조건(`VALIDATION_ERROR`, 유즈케이스는 불리지 않는다):

| 조건 | 예 |
| --- | --- |
| `type`이 없거나 `down`·`up` 밖 | `"hot"` |
| `zone_id`가 uuid가 아님 | `"zone-1"` |
| `hold_minutes`가 5 미만·120 초과 | `0`, `3`, `125`, `-5` |
| `hold_minutes`가 5분 단위가 아님 | `7` |
| 정의되지 않은 칸 | `"message": "..."` |

연속 입력 제한(429)과 안전 범위 초과(409)는 `hold_minutes`와 무관하게 그대로다 — 5분 유지가 끝나도 쿨다운(10분)이 남아 있으면 다시 누를 수 없다.

누른 시각이 자동제어를 멈춘 구간(시간표 전환점 종류 `MANUAL`, 존 목록의 `schedule_kind="MANUAL"`)이면 **409 `ZONE_SCHEDULE_MANUAL_RUN`** 으로 거절한다. `hold_minutes`와 무관하고, 피드백 행도 시간표도 남지 않는다 — 다른 거절(409 `ZONE_SCHEDULE_LIMIT_REACHED` · 429 `ZONE_SCHEDULE_COOLDOWN`)과 같다. 그 구간에는 서버가 아무 명령도 쏘지 않으므로 앱은 ± 버튼을 잠그고, 구간 경계에서 이 거절이 오면 "지금은 자동제어를 멈춘 시간이에요" 같은 문구로 알린다.

Allowed `type`:

| type | 의미 | DB 저장값 |
| --- | --- | --- |
| `down` | 1도 내리기 | `STEP_DOWN` |
| `up` | 1도 올리기 | `STEP_UP` |

옛 표기(`hot`, `cold`, `pause`)와 옛 저장값(`TOO_HOT`, `TOO_COLD`, `PAUSE_AUTOMATION`)을 받는 길은 없다. 모르는 값은 422다.

Response data:

```json
{
  "feedback_id": "uuid",
  "created_at": "2026-06-02T20:12:00+09:00",
  "schedule": {
    "outcome": "APPLIED",
    "zone_id": "uuid",
    "setpoint_c": 25,
    "group_id": "uuid",
    "effective_until": "20:00:00",
    "interrupted_by_off_run": true,
    "stopped_by_rule": false
  }
}
```

`schedule`은 시간표를 건드릴 경로가 아니었으면(= `zone_id`가 없으면) null이다. `outcome`은 셋이다. 자동제어를 멈춘 구간의 누름은 `outcome`이 아니라 위의 409 로 나간다.

| `outcome` | 뜻 | 나머지 칸 |
| --- | --- | --- |
| `APPLIED` | 설정 온도가 실제로 바뀌었다 | 전부 실린다 |
| `OFF_RUN` | 누른 시각이 냉방이 꺼진 구간이라 바꿀 값이 없다 | `zone_id`만. `setpoint_c`·`group_id`·`effective_until`은 null, 두 플래그는 false |
| `RULE_RUN` | 누른 시각이 규칙 구간이라 접수만 하고 규칙 값은 안 건드린다 | `OFF_RUN`과 같다 |

`effective_until`은 이 조정이 닫히는 시각(KST 벽시계, 날짜 없음)이다.

- `hold_minutes`가 없으면 마지막으로 민 전환점 다음의 전환 시각이고, 규칙 전환점에서 멈췄으면 그 규칙 전환점의 시각, 그 요일 끝까지 가면 null이다.
- 자동제어 중지(`MANUAL`) 전환점을 만나면 `hold_minutes`가 있든 없든 그 전환점에서 멈춘다 — `effective_until`은 그 전환점의 시각이고 `outcome`은 `APPLIED`, 두 플래그는 그 전환점 때문에 켜지지 않는다(`stopped_by_rule` false). 그 전환점 뒤의 설정 온도는 밀지 않고 복귀 전환점도 세우지 않는다.
- `hold_minutes`가 있으면 창의 끝(누른 시각 + N분)이다 — 복귀 전환점을 세웠든, 그 시각에 이미 전환점이 있었든 같다. 규칙 전환점에서 멈췄으면 그 규칙 전환점의 시각이다. 창이 그 요일 24:00을 넘으면 `hold_minutes`가 없을 때와 같은 값이다.
- 창 끝의 원래 값이 꺼짐이라 복귀를 안 세웠으면 조정은 창을 닫는 그 꺼짐에서 끝나고 다시 안 이어진다 — `effective_until`은 마지막으로 민 설정 온도 전환점(없으면 누른 시각) 뒤 첫 전환점, 곧 그 꺼짐의 시각이고, `interrupted_by_off_run`은 그보다 앞선 꺼짐만 센다(`hold_minutes`가 없을 때와 같은 계산). 예: 07:00 24도 · 12:30 꺼짐에서 12:00 `up`·60분 → `effective_until` 12:30, `interrupted_by_off_run` false.

`interrupted_by_off_run`은 누른 시각과 `effective_until` 사이에 냉방이 꺼지는 전환점이 끼었는지(조정이 닿는 시간이 토막이다), `stopped_by_rule`은 민 구간이 규칙 전환점을 만나 거기서 끝났는지(그 뒤는 규칙이 맡아 다시 안 이어진다)를 말한다. 규칙 전환점은 꺼짐이 아니라서 `interrupted_by_off_run`에 들지 않는다. 서버는 여기까지만 내고 어떤 문장을 고를지는 화면이 정한다. 좌표(요일·시각)는 싣지 않는다.

Data source:

- `comfort_feedback`
- `zone_schedules`, `zone_schedule_changes`
- Recent events user-facing projection from `comfort_feedback`

### Recent events

#### GET `/api/v1/mobile/recent-events`

매장 사용자가 이해할 수 있는 최근 조치만 반환한다. Raw ACK, command id, sensor log, 내부 운영 링크는 노출하지 않는다.

Query:

| name | required | default | max |
| --- | --- | --- | --- |
| `limit` | No | 20 | 50 |
| `offset` | No | 0 | - (`>= 0`) |

> 2026-08-03: `cursor` → `offset`. 응답의 `next_cursor`도 함께 걷혔다 — "다음 페이지가
> 있나"는 받은 항목 수가 `limit`보다 적은지로 판정한다. 정본은 wire 스냅샷
> `tests/wire/__snapshots__/mobile_recent_events.json`이다(실제 유스케이스가 낸 바이트).

Response data:

```json
{
  "items": [
    {
      "id": "event_001",
      "event_type": "automation_applied",
      "created_at": "2026-06-02T19:42:00+09:00",
      "location": "창가 좌석",
      "action": "자동제어가 냉방 25도로 설정",
      "status": "applied",
      "title": "자동제어 설정이 적용됐습니다",
      "body": "자동제어가 냉방 온도를 25도로 설정했습니다.",
      "detail_rows": [
        { "label": "발생 시각", "value": "2026-06-02T19:42:00+09:00" },
        { "label": "대상", "value": "창가 좌석" },
        { "label": "동작", "value": "냉방 설정" },
        { "label": "설정 온도", "value": "25도" },
        { "label": "상태", "value": "적용 완료" }
      ]
    }
  ]
}
```

> 2026-08-03 재측정: 두 번째 `detail_rows` 라벨은 `위치`가 아니라 **`대상`**이다
> (`_project_device_command`). 이 문서가 `위치`라고 적고 있었다 — 이 엔드포인트의 wire를
> 재는 테스트가 유스케이스를 통째로 stub 하고 있어서 아무도 못 봤다. 지금은 실제
> 유스케이스가 스냅샷을 뜬다.
>
> 전원 끄기(`{"power": false}`)는 모드 문구를 안 빌린다 — `action`이
> `"자동제어가 전원을 끔"`, `동작` 행이 `"전원 끄기"`이고 `설정 온도` 행은 없다.

Data source:

- `device_commands`
- `comfort_feedback`

MVP recent events는 `comfort_feedback`, `device_commands`를 user-facing projection으로 조립한다. `control_decisions`는 직접 노출하지 않는다.

앱 응답에는 원천 테이블 정보인 `source_type`, `source_id`를 직접 노출하지 않는다. 서버 내부에서는 `id = "{source_type}:{source_id}"` 형태의 안정적인 파생 id를 만들고, 앱에는 언제(`created_at`), 어느 위치에(`location`), 어떤 동작이(`action`), 어떤 적용 상태인지(`status`)를 내려준다.

앱에 내부 MQTT 상태인 `PENDING`, `SENT`, `EXPIRED`를 그대로 보여주지 않는다. 사용자-facing status는 우선 `reflected`(요청 반영), `applied`(적용 완료)를 사용한다. 1도 내리기/1도 올리기 요청은 요청이 반영됐다고 보여준다. 자동제어 적용 이벤트는 어떤 설정을 넣었는지와 몇 도로 설정했는지를 포함한다.

### Settings

#### GET `/api/v1/mobile/settings`

Settings 탭 렌더링에 필요한 목표 온도 범위, 영업시간, 휴무일을 반환한다.

Settings endpoint는 설정 준비/수정을 위해 일반 mobile session gate와 분리한다. access token, active member, active membership은 검증하지만 `stores.status`는 `ACTIVE/ONBOARDING/INACTIVE/ARCHIVED` 모두 허용한다.

`temperature_range`는 활성 store-level `control_policies`(aircon_id NULL, status ACTIVE)의 `min_target_temp`/`max_target_temp`에서 온다. 정상 신규 매장은 dashboard store 생성 시 기본 정책(24~26°C, default 25°C)이 함께 생성된다. 활성 정책이 없는 레거시/불완전 매장은 `temperature_range: null`로 명시하고(키는 유지) 영업시간만 서빙한다. store row 자체가 없을 때만 `MOBILE_SETTINGS_NOT_FOUND`.

`business_hours`도 같은 패턴이다. `stores.business_hours`가 아직 저장된 적 없는 매장(레거시/신규)은 `business_hours: null`로 명시한다(키는 유지). 빈 weekly(전 요일 `null`)로 위장하지 않는다 — 전 요일 `null` weekly는 사장님이 명시적으로 저장한 "전 요일 휴무"만 의미한다. 앱은 `business_hours: null`을 미설정으로 해석해 최초 입력 흐름을 보여준다.

Response data:

```json
{
  "temperature_range": { "min_c": 24.0, "max_c": 27.0 },
  "business_hours": {
    "weekly": {
      "mon": { "open": "09:00", "close": "22:00" },
      "tue": { "open": "09:00", "close": "22:00" },
      "wed": { "open": "09:00", "close": "22:00" },
      "thu": { "open": "09:00", "close": "22:00" },
      "fri": { "open": "09:00", "close": "23:00" },
      "sat": { "open": "10:00", "close": "23:00" },
      "sun": null
    },
    "overrides": []
  }
}
```

Data source:

- `control_policies` (temperature_range)
- `stores.business_hours`
- `memberships`

#### PUT `/api/v1/mobile/settings/temperature-range`

목표 온도 범위를 활성 store-level `control_policies`에 저장한다. 이 endpoint는 update-only이며, 활성 store-level 정책이 없으면 새로 만들지 않는다. `default_target_temp`는 새 범위 안으로 클램프(`greatest(min, least(default, max))`)해 `CHECK(min<=default<=max)`를 유지한다.

> Note: 현재 자동제어(Phase 1A)는 `ControlMappingConfig`의 고정 setpoint를 쓰며 아직 `control_policies`를 읽지 않는다. 이 값은 저장되고 GET에 반영되지만, 실제 자동제어 반영은 Phase 2(제어기 정책 연동) 이후다.

Request:

```json
{ "min_c": 24.0, "max_c": 27.0 }
```

검증: `18.0 <= min_c <= max_c <= 30.0` 클라이언트 UI 클램프 / 백엔드는 `16.0 <= min_c`, `max_c <= 30.0` + `min_c <= max_c` + 비유한 값 거부(`INVALID_MOBILE_TEMPERATURE_RANGE`). store row 또는 활성 store-level 정책이 없으면 `MOBILE_SETTINGS_NOT_FOUND`.

Response data:

```json
{
  "temperature_range": { "min_c": 24.0, "max_c": 27.0 },
  "message": "다음 자동제어 판단부터 반영됩니다"
}
```

Data source:

- `control_policies`

#### PUT `/api/v1/mobile/settings/business-hours`

Request:

```json
{
  "weekly": {
    "mon": { "open": "09:00", "close": "22:00" },
    "tue": { "open": "09:00", "close": "22:00" },
    "wed": { "open": "09:00", "close": "22:00" },
    "thu": { "open": "09:00", "close": "22:00" },
    "fri": { "open": "09:00", "close": "23:00" },
    "sat": { "open": "10:00", "close": "23:00" },
    "sun": null
  },
  "overrides": [
    { "date": "2026-09-24", "closed": true, "reason": "holiday" }
  ]
}
```

Validation:

- store row가 있으면 `stores.status`와 무관하게 저장 가능하다. store row가 없으면 `MOBILE_SETTINGS_NOT_FOUND`.
- access token, active member, active membership은 필요하지만, `stores.status`는 저장 가능 여부를 제한하지 않는다.
- 7개 요일이 모두 포함되어야 한다.
- 휴무일은 `null`이다. `{ "open": null, "close": null }` 입력은 저장 시 `null`로 normalize한다.
- 영업일은 `open`, `close`가 모두 있어야 한다.
- `24:00`은 `close`에만 허용한다.
- 24시간 운영은 `00:00~24:00`만 지원한다.
- 자정 넘김 영업시간은 MVP에서 지원하지 않는다.
- 특정일 예외 휴무/특별 영업시간 `overrides`는 MVP에 포함한다.
- override, 중복 날짜 등 세부 검증 규칙은 `docs/api/mobile-api-implementation-plan.md`를 따른다.

Data source:

- `stores.business_hours`

## Current backend status

| Area | Current backend | Remaining work |
| --- | --- | --- |
| API prefix | `/api/v1/mobile` router exists | endpoint implementation completion |
| Auth | mobile assumes bearer session dependency | auth internals are implemented in auth side |
| Store membership | mobile receives `CurrentSession` | mobile usecases stay store-scoped |
| Home | endpoint skeleton exists | aggregate store, sensor, automation, savings |
| Feedback | implemented for `down`, `up` | recent-events projection uses this source |
| Schedule adjust | feedback이 존을 달고 오면 누른 시각부터 그 요일 끝까지, `hold_minutes`가 오면 그 N분만 민다 | 접수증이 `effective_until`, `interrupted_by_off_run`, `stopped_by_rule`을 싣는다 |
| Recent events | endpoint skeleton exists | projection from commands/feedback |
| Settings read | implemented | keep response synced with DTO |
| Temperature range update | implemented | no remaining mobile work |
| Business hours update | endpoint skeleton exists | validation, normalization, JSONB save |
| Response envelope | numeric `status` + `message` | mobile app draft should sync to backend shape |

## Implementation order

구현은 이후 `/goal`에서 진행한다. Mobile 후속 구현 순서는 `docs/api/mobile-api-implementation-plan.md` 기준이다.

1. Implement `PUT /api/v1/mobile/settings/business-hours`.
2. Implement `GET /api/v1/mobile/recent-events`.
3. Implement `GET /api/v1/mobile/home`.
4. Sync mobile app contract if response envelope changes from the current mobile draft.

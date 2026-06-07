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

소셜 provider token을 앱 세션으로 교환한다. 별도 signup/login을 두지 않고 이 endpoint 하나가 OAuth identity 기준 login-or-create를 처리한다.

`members.oauth_provider + oauth_subject`가 이미 있으면 기존 member login으로 처리하고, 없으면 신규 member record를 생성한다. active membership이 있으면 access/refresh token을 발급하고, 없으면 store invite code 입력에 쓸 temporary token을 반환한다.

Request:

```json
{
  "provider": "kakao",
  "provider_token": "provider_access_or_id_token"
}
```

Response data:

```json
{
  "member_id": "uuid",
  "store_id": "uuid-or-null",
  "role": "owner-or-null",
  "membership_status": "active-or-none",
  "requires_store_invite": false,
  "social_session_token": null,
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
  "social_session_token": "temporary_social_session_token",
  "invite_code": "K7M4-92QD"
}
```

Response data:

```json
{
  "member_id": "uuid",
  "store_id": "uuid",
  "role": "owner",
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
    "label": "자동제어 중",
    "active_pause_request": null
  },
  "sensor_status": {
    "temperature_c": 25.1,
    "humidity_percent": 48.0,
    "last_sensor_seen_at": "2026-06-02T20:10:00+09:00"
  },
  "summary": {
    "comfort_status": "comfortable",
    "alert_count": 0,
    "last_successful_control_at": "2026-06-02T19:42:00+09:00",
    "message": "쾌적함을 유지하며 운영 중입니다"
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

Data source:

- `stores`
- `memberships`
- `aircons`
- `nodes`
- `sensor_readings`
- `control_policies`
- `device_commands`
- `control_decisions`
- `comfort_feedback`

Freshness:

| status | 기준 |
| --- | --- |
| `fresh` | 마지막 센서 수신 5분 이내 |
| `delayed` | 5분 초과 15분 이내 |
| `stale` | 15분 초과 |
| `offline` | 앱이 API에 도달하지 못함 |

Savings:

```text
estimated_kwh = avoided_runtime_min / 60 * rated_power_kw * ac_count
```

전력량계가 없으므로 `is_metered`는 `false`이고, `confidence`는 기본적으로 `low` 또는 `insufficient_data`다.

### Feedback

#### POST `/api/v1/mobile/feedback`

매장 사용자의 quick feedback을 저장한다. MVP mobile quick action은 `hot`, `cold`, `pause` 세 가지만 받는다. MVP에서는 즉시 AC command를 발행하지 않는다.

Request:

```json
{
  "type": "hot",
  "current_temp_c": 27.4,
  "current_humidity_percent": 52.0,
  "message": null
}
```

Allowed `type`:

| type | 의미 | DB 저장값 |
| --- | --- | --- |
| `hot` | 너무 더워요 | `TOO_HOT` |
| `cold` | 너무 추워요 | `TOO_COLD` |
| `pause` | 자동제어 중지 요청 | `PAUSE_AUTOMATION` |

Response data:

```json
{
  "feedback_id": "uuid",
  "created_at": "2026-06-02T20:12:00+09:00"
}
```

Data source:

- `comfort_feedback`
- `sensor_readings`
- user-facing event projection from `comfort_feedback`

### Recent events

#### GET `/api/v1/mobile/recent-events`

매장 사용자가 이해할 수 있는 최근 조치만 반환한다. Raw ACK, command id, sensor log, 내부 운영 링크는 노출하지 않는다.

Query:

| name | required | default | max |
| --- | --- | --- | --- |
| `limit` | No | 20 | 50 |
| `cursor` | No | null | - |

Response data:

```json
{
  "items": [
    {
      "id": "event_001",
      "event_type": "automation_applied",
      "title": "자동제어 명령이 적용됐습니다",
      "body": "냉방 운전을 줄이는 상태로 전환했습니다.",
      "source": "automation",
      "zone_name": "창가 좌석",
      "detail_rows": [
        { "label": "발생 시각", "value": "2026-06-02T19:42:00+09:00" },
        { "label": "상태", "value": "적용 완료" }
      ],
      "created_at": "2026-06-02T19:42:00+09:00"
    }
  ],
  "next_cursor": null
}
```

Data source:

- `control_decisions`
- `device_commands`
- `comfort_feedback`
- settings update history if added later

MVP에서는 event 저장 테이블을 따로 두지 않고, 위 테이블에서 user-facing projection으로 조립한다.

### Settings

#### GET `/api/v1/mobile/settings`

Settings 탭 렌더링에 필요한 목표 온도 범위, 영업시간, 휴무일을 반환한다.

Response data:

```json
{
  "temperature_range": {
    "min_c": 24,
    "max_c": 27
  },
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

- `control_policies`
- `stores.business_hours`
- `memberships`

#### PUT `/api/v1/mobile/settings/temperature-range`

Request:

```json
{
  "min_c": 24,
  "max_c": 27
}
```

Validation:

- `min_c <= max_c`
- 값은 백엔드가 정한 안전 HVAC 범위 안에 있어야 한다.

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

- 7개 요일이 모두 포함되어야 한다.
- 휴무일은 `open`, `close`가 모두 `null`이다.
- 영업일은 `open`, `close`가 모두 있어야 한다.
- 앱은 `24:00`을 보낼 수 있고, 백엔드는 내부 canonical representation으로 변환한다.

Data source:

- `stores.business_hours`

## Current backend gap

| Area | Current backend | Needed for TG-70 |
| --- | --- | --- |
| API prefix | `/api/v1/devices` | `/api/v1/mobile` |
| Auth | `X-API-Key` for command endpoints | OAuth social login + bearer token session |
| Store membership | DB schema/model only | active membership resolver |
| Home | no app home endpoint | aggregate store, sensor, automation, savings |
| Feedback | DB schema/model only | create feedback + event projection |
| Pause feedback | DB schema/model only | save `pause` feedback as `PAUSE_AUTOMATION` |
| Recent events | no user-facing projection | projection from decisions/commands/feedback |
| Settings | DB schema/model only | read/update policy and business hours |
| Response envelope | numeric `status` + `message` | mobile draft sync needed |

## Implementation order

1. Add mobile API router at `/api/v1/mobile`.
2. Add auth/session layer: social login adapter placeholder, refresh token persistence, bearer dependency.
3. Add membership resolver: token -> member -> active store membership.
4. Implement `GET /home` from stores, latest sensor readings, policies, commands, decisions.
5. Implement mobile feedback.
6. Implement recent event projection.
7. Implement settings read/update.
8. Sync mobile app contract if response envelope changes from the current mobile draft.

# Dashboard API Implementation Plan

작성일: 2026-06-07
상태: 구현 반영됨. 세부 위험과 후속 개선은 현재 코드/테스트 기준으로 재검토한다.

## 결론

Dashboard API는 Next.js 웹 대시보드가 호출하는 내부 운영 API다. 모바일 앱보다 더 자세한 매장, 장비, 센서 로그, 명령 로그, ACK 상태, 절감 추정 근거를 반환할 수 있다.

현재 dashboard API의 MVP endpoint는 모두 라우터/usecase/repository까지 연결되어 있다. 남은 핵심 위험은 실제 Supabase admin auth env 연결, 실제 디바이스 ACK E2E 검증, savings 추정 근거 데이터 품질이다.

이 문서는 구현자가 `/goal`에서 바로 TDD로 들어갈 수 있게 endpoint 계약, DB 출처, edge case, 테스트 기준, 다른 태스크 대기 조건을 고정한다.

## 고정 전제

- 모든 dashboard endpoint는 `/api/v1/dashboard/*` 아래에 둔다.
- 모든 성공 응답은 `{"status": 200, "data": ..., "message": null}` envelope을 사용한다.
- Request/Response DTO는 `app/core/adapters/inbound/dto/dashboard_request.py`, `app/core/adapters/inbound/dto/dashboard_response.py`에 둔다.
- Router 파일은 `app/core/adapters/inbound/dashboard_router.py`, APIRouter 인스턴스명은 `dashboard_router`를 유지한다.
- Dashboard usecase는 `app/core/application/dashboard/` 아래에 행위 단위로 둔다.
- Dashboard API는 현재 구현된 MVP DB schema 기준으로 구현한다.
- `runtime.sensor_reports`, `runtime.command_logs`는 디바이스 E2E 확인용이며 dashboard source of truth가 아니다.
- 대시보드용 mock 데이터가 필요하면 DB seed로 `stores`, `aircons`, `hubs`, `nodes`, `sensor_readings`, `device_commands`, `control_decisions` 등에 넣는다.
- 구현할 때마다 `기능 분석 -> edge/basic test 작성 -> RED 확인 -> 구현 -> GREEN 검증` 순서를 지킨다.

## 동시 구현 경계

Auth, Mobile, Dashboard는 동시에 구현될 수 있다. Dashboard 태스크는 자기 API를 완성하기 위해 다른 surface의 기능을 임의로 만들지 않는다.

대기해야 하는 경우:

- Dashboard/security 태스크가 dashboard admin 인증 dependency를 아직 만들지 않았으면, dashboard mutation 구현자는 auth verifier를 새로 만들지 않는다. 문서상 dependency로 남기고 해당 mutation은 501 또는 명시적 대기 상태를 유지한다.
- Mobile 태스크가 user-facing projection을 아직 만들지 않았으면, dashboard 태스크가 mobile response DTO나 mobile event projection을 만들지 않는다.
- 자동제어 태스크가 `control_decisions.reasoning.avoided_runtime_min`을 아직 저장하지 않으면, savings API는 그 값을 임의로 계산하지 않는다. 값이 없는 경우 `insufficient_data`를 반환한다.
- 기존 device/MQTT publisher의 `IR_SEND` payload 계약을 찾을 수 없으면, manual control 태스크가 임의 MQTT 계약을 만들지 않는다. `device_commands` 기록 범위와 기존 publisher port 계약을 먼저 확인한다.
- DB migration이 필요한 변경은 해당 task에서 migration과 DB 문서를 함께 변경한다. 다른 task의 미완성 migration을 가정하고 구현하지 않는다.

허용되는 것:

- Dashboard 전용 read model, DTO, usecase, repository query는 dashboard task에서 만든다.
- 이미 존재하는 공통 repository, domain model, error code, response envelope은 dashboard task에서 사용할 수 있다.
- 다른 태스크가 제공해야 하는 dependency는 이름과 계약만 문서화하고, 구현은 해당 태스크가 끝날 때까지 기다린다.

## 현재 구현 상태

| Endpoint | 상태 | 비고 |
| --- | --- | --- |
| `GET /api/v1/dashboard/stores` | 1차 구현됨 | `stores`, `hubs`, `aircons`, `nodes` 기반 |
| `POST /api/v1/dashboard/stores` | 구현됨 | 매장 생성, 기본 store-level 정책 생성, 옵션으로 owner 연결 키 동시 발급 |
| `GET /api/v1/dashboard/stores/{store_id}` | 1차 구현됨 | store 상세, aircons, hubs, nodes, store 기본 policy |
| `POST /api/v1/dashboard/stores/{store_id}/invitations` | 구현됨 | owner 연결 키 발급 |
| `DELETE /api/v1/dashboard/stores/{store_id}/invitations` | 구현됨 | 현재 미사용 owner 연결 키 폐기 |
| `GET /api/v1/dashboard/stores/{store_id}/readings` | 1차 구현됨 | `sensor_readings`, `nodes`, `aircons` 기반 |
| `GET /api/v1/dashboard/stores/{store_id}/commands` | 1차 구현됨 | `device_commands` 기반 |
| `POST /api/v1/dashboard/stores/{store_id}/commands` | 구현됨 | auth/MQTT/device command 기록 연결 |
| `GET /api/v1/dashboard/stores/{store_id}/savings-estimate` | 구현됨 | ACK 된 command와 control decision reasoning 기반 |

## Dashboard Auth

대시보드 접근 제어는 `../web-dashboard/docs/security/web-dashboard-security-plan.md`를 기준으로 한다.

적용 원칙:

- Edge 계층에서 IP allowlist를 적용한다. 우선순위는 Cloudflare Access 또는 Vercel Trusted IPs/WAF다.
- Next.js 대시보드는 Supabase Auth + Google OAuth로 로그인한다.
- `/api/dashboard/*` route handler는 로그인 세션을 확인한 뒤 Supabase access token을 FastAPI `/api/v1/dashboard/*`로 전달한다.
- FastAPI dashboard API는 전달받은 Supabase JWT를 직접 검증하고, 현재 DB의 `members.is_platform_admin = true`인 active member만 dashboard admin으로 허용한다.
- 별도 `dashboard_admins` 테이블이나 `DASHBOARD_ALLOWED_EMAILS` env allowlist는 두지 않는다.
- 대시보드에서 제어 명령을 발행하면 인증된 `members.id`를 명령 요청 로그에 남긴다.

FastAPI 인증 구현 기준:

- Dashboard request는 `Authorization: Bearer <supabase_access_token>`을 사용한다.
- 환경변수는 `TEMPIO_SUPABASE_PROJECT_URL`, `TEMPIO_SUPABASE_ANON_KEY`, `TEMPIO_SUPABASE_JWT_ISSUER`, `TEMPIO_SUPABASE_JWT_AUDIENCE`를 사용한다.
- `TEMPIO_SUPABASE_JWT_ISSUER`를 비워두면 `<TEMPIO_SUPABASE_PROJECT_URL>/auth/v1`을 issuer 기본값으로 본다.
- `TEMPIO_SUPABASE_JWT_AUDIENCE` 기본값은 `authenticated`다.
- FastAPI는 Supabase project의 JWT issuer, audience, expiry를 검증한다.
- Supabase 프로젝트가 asymmetric JWT signing key를 쓰면 `https://<project-ref>.supabase.co/auth/v1/.well-known/jwks.json`의 JWKS로 signature를 검증한다.
- 현재 구현은 Supabase `/auth/v1/user` 서버 검증으로 signature/expiry 유효성을 확인하고, FastAPI에서 token payload의 issuer, audience, expiry도 추가 확인한다.
- FastAPI는 token claim의 `sub`와 `email`을 읽는다. `email`은 Supabase/Google에서 verified 된 값이어야 한다.
- 기존 admin row 조회는 `oauth_provider='google'`, `oauth_subject=<supabase_sub>`, `is_platform_admin=true`, `status='active'` 기준으로 한다.
- 첫 로그인 전에는 우리가 DB에 admin email row를 미리 넣는다. 이 row는 `oauth_provider='google'`, `oauth_subject='pending:<email>'`, `is_platform_admin=true`, `status='active'`를 가진다.
- 실제 Supabase Google OAuth 로그인 후 기존 subject row가 없으면 같은 email의 pending admin row를 찾고, 같은 transaction에서 `oauth_subject`를 실제 Supabase `sub`로 갱신한다.
- pending row도 없거나, `is_platform_admin=false`이거나, `status!='active'`이면 403을 반환한다.
- synthetic provider 값인 `oauth_provider='admin'`은 쓰지 않는다. OAuth provider/subject는 실제 OAuth identity 의미를 유지한다.
- 인증된 dashboard member의 `members.id`는 command mutation에서 `dashboard_ac_control_requests.member_id`와 `device_commands.member_id`에 사용한다.

구현 위치:

- Dashboard admin auth는 `/api/v1/auth/*` endpoint가 아니다. 따라서 `auth_router.py`에 dashboard login endpoint를 만들지 않는다.
- 구현 책임은 dashboard/security task에 둔다. 모바일 Auth task는 모바일 매장 사용자 세션과 token 흐름만 구현한다.
- FastAPI dependency는 `app/common/dependencies.py`에 `get_dashboard_admin_session(...)`으로 둔다.
- Dashboard admin 검증 usecase는 `app/core/application/dashboard/verify_dashboard_admin_usecase.py`에 둔다.
- Supabase access token 검증 port는 `app/core/ports/dashboard_auth.py`에 둔다.
- Supabase JWT/JWKS 또는 `/auth/v1/user` 검증 구현체는 `app/core/adapters/outbound/supabase_dashboard_token_verifier.py`에 둔다.
- `members`의 platform admin 조회와 pending row subject binding은 `app/core/adapters/outbound/postgres_dashboard_admin_repository.py`에 둔다. 이미 dashboard/auth repository가 생겨 있으면 같은 책임의 기존 repository에 합쳐도 되지만, 파일명은 역할이 드러나야 한다.
- Router mutation은 `Depends(get_dashboard_admin_session)`으로 인증된 dashboard member를 받고, 그 `member_id`를 `dashboard_ac_control_requests.member_id`, `device_commands.member_id`에 기록한다.

대기 조건:

- Dashboard/security task가 dashboard admin dependency를 제공하기 전까지 dashboard mutation은 auth 구현을 직접 만들지 않는다.
- Read-only dashboard endpoint는 auth dependency 연결 전에도 DB query 구현을 진행할 수 있지만, production route 보호는 dashboard/security dependency 완료 후 연결한다.
- Dashboard read-only endpoint는 auth dependency가 준비되지 않았다는 이유만으로 구현을 대기하지 않는다.

## 1. Store List

### Endpoint

```http
GET /api/v1/dashboard/stores
Authorization: Bearer <supabase_access_token>
```

### 목표

대시보드 매장 목록과 각 매장의 장비 online count를 반환한다.

### 현재 1차 구현 기준

- `stores`, `hubs`, `aircons`, `nodes` 기준 매장 기본정보와 장비 online count를 반환한다.
- 매장 데이터가 없으면 빈 배열을 반환한다.
- 최신 온도/습도 metric은 1차 구현 범위 밖이므로 `latest_metric = null`로 둔다.
- 오늘 제어 횟수와 alert count는 1차 구현 범위 밖이므로 `0`으로 둔다.

### 완료 기준

- store가 없으면 `items: []`를 반환한다.
- hub/node count가 store별로 집계된다.
- 성공 응답은 envelope을 따른다.

## 2. Store Detail

### Endpoint

```http
GET /api/v1/dashboard/stores/{store_id}
Authorization: Bearer <supabase_access_token>
```

### 목표

대시보드 매장 상세, 에어컨 목록, 허브 목록, 노드 목록, 자동제어 정책 요약을 반환한다.

### 현재 1차 구현 기준

- `stores`, `aircons`, `hubs`, `nodes`, `control_policies`를 조회한다.
- active owner membership이 있으면 `owner` 요약을 포함한다.
- store 기본 정책만 반환한다. 기준은 `control_policies.aircon_id is null`, `status = 'ACTIVE'`다.
- 최신 센서값은 1차 구현 범위 밖이므로 `latest_metric = null`로 둔다.
- store_id가 존재하지 않으면 404를 반환한다.

### 완료 기준

- 존재하는 store는 상세 aggregate를 반환한다.
- 없는 store는 404를 반환한다.
- aircons, hubs, nodes는 빈 배열일 수 있다.

## 3. Sensor Reading Logs

### Endpoint

```http
GET /api/v1/dashboard/stores/{store_id}/readings?limit=100&cursor=<cursor>
Authorization: Bearer <supabase_access_token>
```

### 목표

매장에 속한 센서 노드의 최근 센서 수신값을 반환한다.

### 현재 1차 구현 기준

- `sensor_readings`를 `nodes`, `aircons`와 join해서 store에 속한 `SENSOR_NODE`의 값만 반환한다.
- 정렬은 `measured_at desc, id desc` 기준이다.
- `limit` 기본값은 100, 최대 500이다.
- 1차 구현에서는 `limit`만 적용하고 `next_cursor = null`을 반환한다.
- store_id가 존재하지 않으면 404를 반환한다.

### 완료 기준

- 최신순으로 sensor readings가 반환된다.
- `IR_NODE` 값은 포함하지 않는다.
- 없는 store는 404를 반환한다.

## 4. Command Logs

### Endpoint

```http
GET /api/v1/dashboard/stores/{store_id}/commands?limit=50&cursor=<cursor>
Authorization: Bearer <supabase_access_token>
```

### 목표

매장 제어 명령과 ACK 로그를 반환한다.

### 현재 1차 구현 기준

- `device_commands`를 기준으로 조회한다.
- `aircon_id`, `node_id`, `hub_id`, `decision_id` 연결을 통해 store scope를 판정한다.
- `limit` 기본값은 50, 최대 200이다.
- 1차 구현에서는 `limit`만 적용하고 `next_cursor = null`을 반환한다.
- store_id가 존재하지 않으면 404를 반환한다.

### 완료 기준

- command status, sent_at, acked_at, failure reason을 반환한다.
- 기존 store에 command가 없으면 빈 배열을 반환한다.
- 없는 store는 404를 반환한다.

## 5. Savings Estimate

### Endpoint

```http
GET /api/v1/dashboard/stores/{store_id}/savings-estimate?period=today
Authorization: Bearer <supabase_access_token>
```

### 목표

매장 절감 추정과 근거를 반환한다. 실측 전력량계가 없으므로 실제 전기요금 절감액처럼 표현하지 않는다.

### Response data

```json
{
  "period": "today",
  "estimated_kwh": 1.2,
  "avoided_runtime_min": 30,
  "assumed_power_kw": 2.4,
  "ac_count": 2,
  "confidence": "low",
  "method": "control_decision_reasoning_based",
  "basis": "ACK 된 자동제어 판단의 avoided_runtime_min과 에어컨 rated_kw 기준 추정",
  "is_metered": false
}
```

근거가 부족하면:

```json
{
  "period": "today",
  "estimated_kwh": null,
  "avoided_runtime_min": null,
  "assumed_power_kw": null,
  "ac_count": 2,
  "confidence": "insufficient_data",
  "method": "control_decision_reasoning_based",
  "basis": "ACK 된 자동제어 판단 또는 avoided_runtime_min 근거가 부족합니다",
  "is_metered": false
}
```

### 확정된 구현 기준

- `period`는 `today`만 지원한다. 그 외 값은 400을 반환한다.
- `period`가 `today`가 아니면 dashboard error code `DASHBOARD_INVALID_PERIOD`를 사용한다.
- store_id가 존재하지 않으면 404를 반환한다.
- `ac_count`는 해당 store의 `aircons.status = 'ACTIVE'` 개수다.
- `is_metered`는 항상 `false`다.
- `assumed_power_kw`는 절감 후보로 사용된 decision 대상 aircon의 `aircons.rated_kw` 합계다.
- 충분한 근거 데이터가 없으면 `estimated_kwh = null`, `avoided_runtime_min = null`, `confidence = "insufficient_data"`를 반환한다.
- 충분한 근거 데이터가 있더라도 실측값이 아니므로 `confidence`는 최대 `"low"`로 제한한다.

### 데이터 출처

- `stores`
- `aircons`
- `control_decisions`
- `device_commands`

### 계산 정책

- 자동제어 판단 중 `command_issued = true`인 row만 절감 후보로 본다.
- `device_commands.status = 'ACKED'`인 명령만 실제 적용된 절감 후보로 본다.
- `decided_action = 'COOL_OFF'`는 냉방 off로 인한 런타임 회피 후보로 본다.
- `decided_action = 'FAN_ONLY'`는 냉방을 송풍 운전으로 전환한 런타임 회피 후보로 본다.
- `decided_action = 'ADJUST_TEMP'`는 1차 구현에서 제외한다.
- `decided_action = 'HEAT_ON'`은 난방 제어 판단이므로 냉방 절감 추정 후보에서 제외한다.
- `decided_action = 'MAINTAIN'`, `COOL_ON`은 절감 후보에서 제외한다.
- `estimated_kwh`는 절감 후보 decision별로 `avoided_runtime_min / 60 * aircon.rated_kw`를 계산한 뒤 합산한다.
- `assumed_power_kw`는 위 계산에 사용된 절감 후보 decision들의 대상 aircon `rated_kw`를 합산한다.

### 자동제어 로직 책임

- `avoided_runtime_min`은 savings API가 임의로 계산하지 않는다.
- 자동제어 로직은 `control_decisions` row를 만들 때 절감 시간 추정이 가능한 결정에만 `reasoning.avoided_runtime_min`을 넣는다.
- `reasoning.avoided_runtime_min`은 숫자 minute 단위다.
- 자동제어 로직이 절감 시간을 판단할 근거가 없으면 이 값을 넣지 않는다.
- savings API는 이 값을 신뢰 가능한 실측값으로 보지 않고, 추정 계산의 입력값으로만 사용한다.

### 대기 조건

- 자동제어 태스크가 `reasoning.avoided_runtime_min`을 저장하지 않았으면 savings API가 직접 추정 시간을 만들지 않는다.
- `aircons.rated_kw`가 없으면 kWh 계산을 하지 않고 `insufficient_data`를 반환한다.
- 저장형 절감 이벤트 테이블은 현재 만들지 않는다. 숫자 재현성, 감사, 근거 이벤트 고정이 필요해질 때 `savings_events` 또는 `savings_estimates`를 별도 DB 태스크로 만든다.

### Tests to write first

1. store가 없으면 404를 반환한다.
2. `period=today`는 통과한다.
3. `period`가 today가 아니면 400을 반환한다.
4. ACK 된 `COOL_OFF` decision에 `reasoning.avoided_runtime_min`과 `aircons.rated_kw`가 있으면 kWh를 계산한다.
5. ACK 된 `FAN_ONLY` decision에 `reasoning.avoided_runtime_min`과 `aircons.rated_kw`가 있으면 kWh를 계산한다.
6. `HEAT_ON`, `COOL_ON`, `MAINTAIN`은 절감 후보에서 제외한다.
7. `ADJUST_TEMP`는 1차 구현에서 제외한다.
8. `device_commands.status != 'ACKED'`이면 절감 후보에서 제외한다.
9. `reasoning.avoided_runtime_min`이 없으면 `insufficient_data`를 반환한다.
10. `aircons.rated_kw`가 없으면 `insufficient_data`를 반환한다.

## 6. Manual Control

### Endpoint

```http
POST /api/v1/dashboard/stores/{store_id}/commands
Authorization: Bearer <supabase_access_token>
Content-Type: application/json
```

### 목표

대시보드에서 수동 에어컨 제어 명령을 발행하고, 사람이 누른 조작 요청과 실제 장치 명령을 DB에 기록한다.

### Request data

현재 DTO 기준:

```json
{
  "aircon_id": "uuid",
  "mode": "COOL",
  "power": "ON",
  "target_temp_c": 24,
  "fan": "AUTO",
  "swing": "OFF"
}
```

허용 mode:

```text
COOL
HEAT
DRY
FAN
AUTO
```

### 해야 할 일

- 요청자가 Supabase Auth + `members.is_platform_admin` 기준 내부 대시보드 권한이 있는지 확인한다.
- target aircon이 해당 store에 속하는지 검증한다.
- target aircon에 연결된 IR node 또는 hub command target을 찾는다.
- 의미 단위 AC control payload를 검증한다.
- `dashboard_ac_control_requests`에 사람이 누른 조작 요청을 기록한다.
- `device_commands`에 실제 장치로 발행할 명령과 ACK 상태를 기록한다. `command_type`은 기존 DB/MQTT 계약의 `IR_SEND`를 사용한다.
- MQTT publish는 기존 device/MQTT 쪽 `IR_SEND` payload 계약을 사용한다. MQTT 쪽은 이 task에서 변경하지 않는다.
- ACK는 별도 polling endpoint 없이 commands 목록 재조회로 확인한다.
- MQTT publish가 실패해도 사람이 버튼을 누른 운영 로그는 남긴다.
- MQTT publish 실패 시 `dashboard_ac_control_requests` row와 `device_commands` row를 남기고, `device_commands.status = 'FAILED'`, `error_message`에 실패 이유를 기록한다.
- MQTT publish 실패 시 API는 HTTP/envelope 성공 응답을 유지하고, `ManualControlResponse.status = "FAILED"`를 반환한다.

### 데이터 출처

- `dashboard_ac_control_requests`
- `device_commands`
- `aircons`
- `nodes`
- `hubs`
- 기존 MQTT publisher port와 `IR_SEND` payload 계약

### 대기 조건

- Dashboard admin auth dependency가 없으면 이 endpoint는 구현하지 않고 대기한다.
- 기존 MQTT publisher `IR_SEND` payload 계약을 찾을 수 없으면 임의 payload를 만들지 않고 대기한다.
- manual control request target은 `aircon_id` 기준으로 받는다.
- backend는 해당 aircon이 store에 속하는지 확인한 뒤, 연결된 IR node 또는 hub command target을 찾는다.
- target IR node 조회 기준이 확정되지 않았으면 DB 기록만 먼저 구현하지 않는다. 실제 발행과 기록이 어긋날 수 있기 때문이다.

### Tests to write first

1. admin이 아니면 403을 반환한다.
2. store가 없으면 404를 반환한다.
3. aircon이 store에 속하지 않으면 404 또는 403을 반환한다.
4. payload validation이 실패하면 400을 반환한다.
5. 정상 요청이면 `dashboard_ac_control_requests` row를 만든다.
6. 정상 요청이면 `device_commands` row를 `PENDING`으로 만든다.
7. MQTT publish가 호출된다.
8. MQTT publish 실패 시 `dashboard_ac_control_requests` row와 `device_commands(status='FAILED')` row를 남긴다.
9. MQTT publish 실패 시 응답 envelope은 200이고 `data.status = "FAILED"`다.

## 구현 전 확인할 질문

현재 구현 전 미확정 질문 없음.

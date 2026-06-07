# Greengorae MVP Database Design

작성일: 2026-06-06
상태: MVP DB 설계 1차 완료본, Business/Store 설계와 Device 설계 병합 완료

## 결론

이 문서는 그린고래 MVP의 계정, 매장 기본정보, 매장 권한, 초대코드, refresh token, 디바이스, 센서 시계열, 기상 시계열, 대시보드 에어컨 조작 요청, 제어 명령, 자동 제어 판단, 매장 사용자 요청 로그 설계를 정리한다.

현재 설계가 담는 범위는 다음 17개 테이블이다.

- `members`
- `stores`
- `memberships`
- `store_invitations`
- `refresh_tokens`
- `aircons`
- `hubs`
- `nodes`
- `sensor_readings`
- `device_status_logs`
- `weather_readings`
- `control_policies`
- `comfort_feedback`
- `dashboard_ac_control_requests`
- `device_commands`
- `control_decisions`
- `settings_update_events`

아직 빠진 범위는 저장형 절감 추정, 실측 전력량, 대시보드 명령 보안 감사 확장이다.

## 검토한 문서

### Mobile app

- `../mobile-app/docs/DESIGN.md`
- `../mobile-app/docs/api-contract.md`
- `../mobile-app/docs/architecture.md`
- `../mobile-app/docs/db-schema.md`
- `../mobile-app/docs/mvp-frontend-db-api-spec.md`
- `../mobile-app/docs/openapi.yaml`
- `../mobile-app/docs/superpowers/plans/2026-06-02-mobile-app-mvp-implementation.md`
- `../mobile-app/docs/superpowers/specs/2026-06-02-mobile-app-mvp-design.md`
- `../mobile-app/drafts/approved/README.md`
- `../mobile-app/drafts/approved/*.html`

### Web dashboard

- `../web-dashboard/docs/contracts/web-dashboard-api-spec.md`
- `../web-dashboard/docs/plans/web-dashboard-frontend-priority.md`
- `../web-dashboard/docs/research/mvp-frontend-db-api-spec.md`
- `../web-dashboard/docs/research/runwise-energy-metering-research.md`
- `../web-dashboard/docs/research/web-dashboard-app-feature-plan.md`
- `../web-dashboard/docs/reviews/2026-06-02-web-dashboard-spec-review.md`
- `../web-dashboard/docs/security/web-dashboard-security-plan.md`
- `../web-dashboard/docs/specs/design.md`
- `../web-dashboard/docs/specs/web-dashboard-feature-spec.md`
- `../web-dashboard/docs/superpowers/plans/2026-06-02-web-dashboard-mvp.md`

## Naming

DB 컬럼명은 `snake_case`를 기준으로 한다.

앱/API 레이어에서 `createdAt`, `isPlatformAdmin`처럼 `camelCase`를 쓰더라도 DB에는 `created_at`, `is_platform_admin`처럼 저장한다.

UUID는 MVP 설계 기준으로 UUID v7을 사용한다.

시계열 테이블은 PostgreSQL + TimescaleDB hypertable 운영을 전제로 한다.

## Tables

### members

우리 서비스의 사용자 계정이다. 외부 소셜 계정 자체가 아니라, 그 소셜 로그인으로 식별된 내부 서비스 사용자다.

비밀번호 로그인은 MVP 범위에 없다. 소셜 로그인만 사용한다.

| Column | Type | Required | Notes |
| --- | --- | --- | --- |
| `id` | UUID v7 | Yes | Primary key |
| `email` | Text | No | 보조 연락/표시 정보. 로그인 식별자로 쓰지 않음 |
| `name` | Text | Yes | 표시 이름 |
| `phone` | Text | No | 전화번호 |
| `birthdate` | Date | No | 생년월일 |
| `gender` | Text | No | 성별 값. provider/프로필 정책 확정 전까지 text |
| `region` | Text | No | 사용자 지역 |
| `oauth_provider` | Text | Yes | `kakao`, `naver`, `google`, `apple` |
| `oauth_subject` | Text | Yes | provider가 내려주는 user id/sub |
| `is_platform_admin` | Boolean | Yes | 서비스 전체 관리자 여부. Default `false` |
| `status` | Text | Yes | `active`, `suspended`. 탈퇴는 `withdrawn_at`으로 표현 |
| `withdrawn_at` | Timestamptz | No | 탈퇴 시각. null이면 탈퇴하지 않은 계정 |
| `terms_agreed_at` | Timestamptz | No | 서비스 약관 동의 시각 |
| `privacy_agreed_at` | Timestamptz | No | 개인정보 처리방침 동의 시각 |
| `marketing_opt_in` | Boolean | Yes | 마케팅 수신 동의 여부. Default `false` |
| `created_at` | Timestamptz | Yes | 생성 시각 |
| `updated_at` | Timestamptz | Yes | 수정 시각 |

Constraints:

- 로그인 식별자는 `oauth_provider + oauth_subject` 조합이다.
- `unique(oauth_provider, oauth_subject)`를 둔다.
- `email` unique 여부는 아직 확정하지 않는다. 이메일은 변경되거나 숨겨질 수 있고, Apple private relay처럼 실제 개인 이메일이 아닐 수 있다.
- 탈퇴 여부는 `status = withdrawn` 값이 아니라 `withdrawn_at is not null`로 판단한다.
- `is_platform_admin = true`는 서비스 운영자 권한이다. 매장 owner/manager와 같은 뜻이 아니다.
- 매장 내 권한은 `memberships.store_role`로만 판단한다.
- `members.role`은 두지 않는다. 플랫폼 권한, 매장 권한, 결제 책임을 한 필드에 섞지 않기 위해서다.
- 대시보드 admin 선등록 row는 `oauth_provider = 'google'`, `oauth_subject = 'pending:<email>'`, `is_platform_admin = true`, `status = 'active'`로 둔다.
- 첫 Supabase Google OAuth 로그인 때 verified email이 pending admin row와 일치하면 같은 transaction에서 `oauth_subject`를 실제 Supabase `sub`로 갱신한다.
- `oauth_provider = 'admin'` 같은 synthetic provider는 쓰지 않는다. provider/subject는 실제 OAuth identity 의미를 유지한다.
- DB에는 email unique가 없으므로 운영 seed/runbook은 같은 email의 active pending admin row를 1개만 만들도록 관리한다.

### stores

운영 대상 매장이다. 센서/허브/제어 데이터가 붙는 기준 엔티티다.

| Column | Type | Required | Notes |
| --- | --- | --- | --- |
| `id` | UUID v7 | Yes | Primary key |
| `name` | Text | Yes | 매장명 |
| `address` | Text | Yes | 원문 주소 문자열 |
| `region` | Text | Yes | 필터/통계/날씨 연동용 지역. 예: `서울 강남구` |
| `store_type` | Text | Yes | 매장 종류. 예: `pc_room`, `cafe`, `restaurant` |
| `status` | Text | Yes | `ACTIVE`, `INACTIVE`, `ONBOARDING`, `ARCHIVED` |
| `floor_area_m2` | Numeric | No | 매장 면적. DB는 m2 기준 저장, UI는 평 입력 가능 |
| `aircon_count` | Integer | Yes | 매장 에어컨 대수 |
| `business_hours` | JSONB | No | 요일별 영업시간과 특정일 휴무/예외 |
| `created_at` | Timestamptz | Yes | 생성 시각 |
| `updated_at` | Timestamptz | Yes | 수정 시각 |

Constraints:

- `aircon_count >= 0`
- `floor_area_m2 is null or floor_area_m2 > 0`
- `status`는 `ACTIVE`, `INACTIVE`, `ONBOARDING`, `ARCHIVED` 중 하나다.
- `name` 단독 unique는 걸지 않는다.
- `address` 단독 unique도 걸지 않는다.
- 주소는 MVP에서 도/시/구/동으로 쪼개지 않고 원문 문자열로 저장한다. 검색/정제 요구가 생기면 `region_code`, `latitude`, `longitude`, `address_detail`을 후속 추가한다.
- 개별 에어컨 브랜드, 모델, IR 프로토콜, 설치 위치, 허브/노드 연결은 `stores`가 아니라 센서/디바이스 DB 영역이다.

`business_hours` 예시:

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
    { "date": "2026-09-24", "closed": true, "reason": "holiday" },
    { "date": "2026-09-25", "open": "12:00", "close": "18:00" }
  ]
}
```

### aircons

매장에 설치된 개별 에어컨이다. `stores.aircon_count`는 매장 입력/요약값이고, 실제 제어와 센서 연결은 `aircons`를 기준으로 한다.

| Column | Type | Required | Notes |
| --- | --- | --- | --- |
| `id` | UUID v7 | Yes | Primary key |
| `store_id` | UUID v7 | Yes | FK to `stores.id` |
| `name` | Text | Yes | 에어컨 표시명. 예: `1층 홀`, `서버룸` |
| `brand` | Text | Yes | 제조사. 펌웨어 NVS와 동기화될 수 있음 |
| `protocol` | Text | Yes | IR 프로토콜 코드. 펌웨어 NVS와 동기화될 수 있음 |
| `model` | Text | No | 모델명 |
| `rated_kw` | Numeric | No | 정격 소비전력 kW |
| `install_location` | Text | No | 설치 위치 상세 |
| `status` | Text | Yes | `ACTIVE`, `INACTIVE`, `MAINTENANCE` |
| `created_at` | Timestamptz | Yes | 생성 시각 |
| `updated_at` | Timestamptz | Yes | 수정 시각 |

Constraints:

- `status`는 `ACTIVE`, `INACTIVE`, `MAINTENANCE` 중 하나다.
- `rated_kw is null or rated_kw > 0`
- 같은 매장 안에서 `name`은 중복되지 않는 편이 좋다. PostgreSQL 기준 `unique(store_id, name)` 후보.
- `stores.aircon_count`와 실제 active `aircons` 개수는 운영 중 어긋날 수 있다. MVP에서는 `stores.aircon_count`를 초기 입력/추정값으로 두고, 디바이스 등록이 완료되면 active `aircons` 개수로 검증한다.

### hubs

매장에 설치된 허브 ESP32다. 노드와 서버 사이의 MQTT/BLE 중계 기준 장치다.

| Column | Type | Required | Notes |
| --- | --- | --- | --- |
| `id` | UUID v7 | Yes | Primary key |
| `store_id` | UUID v7 | Yes | FK to `stores.id` |
| `name` | Text | Yes | 허브 표시명. 예: `카운터 허브`, `1층 메인 허브` |
| `mac_address` | Text | Yes | ESP32 MAC address. Unique |
| `firmware_version` | Text | Yes | 허브 펌웨어 버전 |
| `ip_address` | Text | No | 로컬 IP. 디버그용 |
| `status` | Text | Yes | `ONLINE`, `OFFLINE`, `PROVISIONING` |
| `last_seen_at` | Timestamptz | No | 마지막 서버 통신 시각 |
| `created_at` | Timestamptz | Yes | 생성 시각 |
| `updated_at` | Timestamptz | Yes | 수정 시각 |

Constraints:

- `mac_address`는 전체 시스템에서 unique다.
- `status`는 `ONLINE`, `OFFLINE`, `PROVISIONING` 중 하나다.
- `last_seen_at`은 서버가 수신한 헬스/메시지 기준으로 갱신한다.

### nodes

에어컨별 센서 노드와 IR 노드다. 은수 Device 설계 기준으로 `COMBO` 노드는 두지 않고, `1 에어컨 = SENSOR_NODE 1개 + IR_NODE 1개`를 기본 모델로 한다.

| Column | Type | Required | Notes |
| --- | --- | --- | --- |
| `id` | UUID v7 | Yes | Primary key |
| `aircon_id` | UUID v7 | Yes | FK to `aircons.id` |
| `hub_id` | UUID v7 | Yes | FK to `hubs.id` |
| `name` | Text | No | 노드 표시명. 예: `홀 중앙 센서`, `1번 에어컨 IR`. 초기 등록 때 없을 수 있음 |
| `mac_address` | Text | Yes | ESP32-C3 MAC address. Unique |
| `node_type` | Text | Yes | `SENSOR_NODE`, `IR_NODE` |
| `firmware_version` | Text | Yes | 노드 펌웨어 버전 |
| `install_location` | Text | No | 실제 설치 위치. 예: `홀 중앙 천장`, `카운터 오른쪽 벽면` |
| `install_note` | Text | No | 설치/페어링 메모. 예: `1번 에어컨과 페어링` |
| `status` | Text | Yes | `ONLINE`, `OFFLINE`, `PROVISIONING` |
| `last_seen_at` | Timestamptz | No | 마지막 서버 통신 시각 |
| `created_at` | Timestamptz | Yes | 생성 시각 |
| `updated_at` | Timestamptz | Yes | 수정 시각 |

Constraints:

- `mac_address`는 전체 시스템에서 unique다.
- `node_type`은 `SENSOR_NODE`, `IR_NODE` 중 하나다.
- `status`는 `ONLINE`, `OFFLINE`, `PROVISIONING` 중 하나다.
- 같은 `aircon_id`에는 active/provisioning `SENSOR_NODE` 1개, active/provisioning `IR_NODE` 1개만 허용하는 partial unique index를 둔다.
- `hub_id`가 가리키는 hub의 `store_id`와 `aircon_id`가 가리키는 aircon의 `store_id`는 같아야 한다. DB constraint만으로 어려우면 등록/수정 서비스 로직에서 검증한다.

### memberships

멤버가 특정 매장에 어떤 권한으로 속해 있는지를 나타낸다.

| Column | Type | Required | Notes |
| --- | --- | --- | --- |
| `id` | UUID v7 | Yes | Primary key |
| `member_id` | UUID v7 | Yes | FK to `members.id` |
| `store_id` | UUID v7 | Yes | FK to `stores.id` |
| `store_role` | Text | Yes | `owner`, `manager`, `staff`, `viewer` |
| `status` | Text | Yes | `active`, `archived` |
| `created_at` | Timestamptz | Yes | 생성 시각 |
| `updated_at` | Timestamptz | Yes | 수정 시각 |

Role meanings:

| Role | Meaning |
| --- | --- |
| `owner` | 매장 최종 책임자. MVP에서는 active owner를 매장당 1명만 둔다 |
| `manager` | 공동관리자. 여러 명 가능 |
| `staff` | 실무 사용자 |
| `viewer` | 조회 전용 사용자 |

Constraints:

- 하나의 member는 같은 store에 active/archived 여부와 관계없이 membership을 1개만 가질 수 있다.
- `unique(member_id, store_id)`를 둔다.
- 하나의 store에는 active owner membership이 1개만 존재할 수 있다.
- PostgreSQL 기준 `unique(store_id) where store_role = 'owner' and status = 'active'`를 둔다.
- `is_billing_manager`는 두지 않는다. MVP에서는 active owner 1명이 매장 최종 책임자이자 결제 책임자다.

### store_invitations

소셜 로그인 후 매장 membership을 만들기 위한 초대코드다.

MVP 초대는 링크가 아니라 리터럴 코드 입력 방식이다. 원본 초대코드 문자열은 생성 직후 화면/응답에서만 보여주고 DB에는 저장하지 않는다.

| Column | Type | Required | Notes |
| --- | --- | --- | --- |
| `id` | UUID v7 | Yes | Primary key |
| `store_id` | UUID v7 | Yes | FK to `stores.id` |
| `code_hash` | Text | Yes | 원본 초대코드의 hash. Unique |
| `invite_role` | Text | Yes | `owner`, `manager`, `staff`, `viewer` |
| `expires_at` | Timestamptz | Yes | 만료 시각 |
| `revoked_at` | Timestamptz | No | 운영자가 폐기한 시각 |
| `used_at` | Timestamptz | No | 사용 완료 시각. null이면 미사용 |
| `created_by_member_id` | UUID v7 | No | FK to `members.id`. 초대코드를 발급한 platform admin. 없을 수 있음 |
| `created_at` | Timestamptz | Yes | 생성 시각 |

Constraints:

- `code_hash`는 전체 시스템에서 unique다.
- 원본 초대코드는 저장하지 않는다.
- `invite_role`은 `owner`, `manager`, `staff`, `viewer` 중 하나다.
- 초대는 일회용이다. `max_uses`, `used_count`를 두지 않는다.
- `updated_at`은 두지 않는다. 상태 변경 시각은 `used_at`, `revoked_at`으로 표현한다.
- `used_by_member_id`는 MVP에서 두지 않는다. 성공 시 생성된 `memberships`로 역추적한다.

사용 가능 조건:

- `used_at is null`
- `revoked_at is null`
- `expires_at > now()`

사용 처리:

1. 초대코드 원본을 hash한다.
2. `store_invitations.code_hash`로 row를 찾는다.
3. 사용 가능 조건을 검증한다.
4. `invite_role = 'owner'`라면 해당 매장에 active owner가 없는지 확인한다.
5. 같은 `member_id`, `store_id` membership이 없는지 확인한다.
6. `memberships` row를 생성한다.
7. `store_invitations.used_at`을 기록한다.

`memberships` 생성과 `used_at` 기록은 같은 트랜잭션에서 처리한다.

권한 규칙:

- `store_invitations` 생성은 일반 매장 멤버가 할 수 없다.
- `members.is_platform_admin = true`인 우리팀/platform admin만 생성할 수 있다.
- `created_by_member_id`는 초대코드를 발급한 platform admin member를 의미한다. 발급자 추적값이 없으면 null일 수 있다.

### refresh_tokens

소셜 로그인 이후 우리 서비스 세션을 유지하기 위한 refresh token 상태다.

정책:

- 단일 디바이스만 지원한다.
- refresh token은 JWT다.
- JWT payload의 `jti`를 UUID v7로 만들고, 그 값을 `refresh_tokens.id`로 저장한다.
- access token refresh 시 refresh token도 새로 발급한다.
- 새 refresh token 발급 시 이전 refresh token row는 `revoked_at` 처리하고 새 row를 생성한다.
- reuse detection은 MVP 범위 밖이다.

| Column | Type | Required | Notes |
| --- | --- | --- | --- |
| `id` | UUID v7 | Yes | Primary key. refresh JWT payload의 `jti`와 동일 |
| `member_id` | UUID v7 | Yes | FK to `members.id` |
| `expires_at` | Timestamptz | Yes | 만료 시각 |
| `revoked_at` | Timestamptz | No | 폐기 시각 |
| `created_at` | Timestamptz | Yes | 생성 시각 |

Constraints:

- active refresh token은 member당 1개만 허용한다.
- PostgreSQL 기준 `unique(member_id) where revoked_at is null`를 둔다.
- 만료 여부는 DB partial index에 넣지 않고 검증 로직에서 `expires_at > now()`로 확인한다.
- `token_hash`는 두지 않는다. JWT 서명 검증 후 payload의 `jti`와 DB row를 비교하는 구조이기 때문이다.
- `last_used_at`은 두지 않는다. refresh token이 일회용으로 교체되기 때문이다.
- `updated_at`은 두지 않는다. 새 token은 새 row의 `created_at`, 이전 token 폐기는 `revoked_at`으로 표현한다.

검증 조건:

- refresh JWT 서명이 유효하다.
- JWT `jti`가 `refresh_tokens.id`와 같다.
- JWT `sub`가 `refresh_tokens.member_id`와 같다.
- `revoked_at is null`
- `expires_at > now()`

### sensor_readings

센서 노드가 측정한 실내 온습도 시계열이다. TimescaleDB hypertable로 운영한다.

| Column | Type | Required | Notes |
| --- | --- | --- | --- |
| `id` | UUID v7 | Yes | Composite primary key 일부. PK는 `(measured_at, id)` |
| `node_id` | UUID v7 | Yes | FK to `nodes.id`. 센서 노드 |
| `temperature` | Numeric | Yes | 실내 온도, Celsius |
| `humidity` | Numeric | No | 실내 습도, percent |
| `extra` | JSONB | No | 확장 센서값. 예: `co2`, `illuminance` |
| `measured_at` | Timestamptz | Yes | 노드 기준 측정 시각 |
| `created_at` | Timestamptz | Yes | 서버 수신/저장 시각 |

Constraints:

- `node_id`는 `nodes.node_type = SENSOR_NODE`인 노드만 허용한다. DB constraint로 어렵다면 수신 서비스에서 검증한다.
- 온도와 습도는 자주 조회하므로 컬럼으로 유지한다.
- `co2`, `illuminance` 등 확장 센서는 컬럼을 늘리지 않고 `extra`에 둔다.
- 약 30초 주기 수집을 전제로 한다. 하루 매장당 약 2,880건 수준이다.
- hypertable partition key는 `measured_at`이다. TimescaleDB 제약에 맞춰 PK는 `(measured_at, id)`로 둔다.

### device_status_logs

허브와 노드의 헬스 상태를 통합 기록하는 시계열 로그다. 기존 `node_status_logs` 대신 허브와 노드를 함께 다루는 폴리모픽 구조다.

| Column | Type | Required | Notes |
| --- | --- | --- | --- |
| `id` | UUID v7 | Yes | Composite primary key 일부. PK는 `(recorded_at, id)` |
| `device_type` | Text | Yes | `HUB`, `SENSOR_NODE`, `IR_NODE` |
| `device_id` | UUID v7 | Yes | `hubs.id` 또는 `nodes.id`. FK 없음 |
| `battery_level` | Integer | No | 배터리 잔량 percent |
| `rssi` | Integer | Yes | BLE RSSI dBm |
| `uptime_seconds` | Integer | Yes | 부팅 후 경과 시간 |
| `free_heap` | Integer | No | 남은 heap bytes |
| `is_online` | Boolean | Yes | 온라인 여부 |
| `recorded_at` | Timestamptz | Yes | 장치/허브 기준 기록 시각 |
| `created_at` | Timestamptz | Yes | 서버 수신/저장 시각 |

Constraints:

- `device_type`은 `HUB`, `SENSOR_NODE`, `IR_NODE` 중 하나다.
- `device_id`는 폴리모픽 참조라 FK를 걸지 않는다.
- 쓰기 경로에서는 `device_type = HUB`이면 `hubs.id`, 그 외에는 `nodes.id` 존재 여부를 검증한다.
- `rssi`는 BLE RSSI 기준 dBm 값이다.
- hypertable partition key는 `recorded_at`이다. TimescaleDB 제약에 맞춰 PK는 `(recorded_at, id)`로 둔다.

### weather_readings

매장 지역별 외기 시계열이다. 동일 `region`에 속한 매장은 같은 외기 데이터를 공유한다.

| Column | Type | Required | Notes |
| --- | --- | --- | --- |
| `id` | UUID v7 | Yes | Composite primary key 일부. PK는 `(measured_at, id)` |
| `region` | Text | Yes | `stores.region`과 매칭되는 지역 키 |
| `temperature` | Numeric | Yes | 외기 온도, Celsius |
| `humidity` | Numeric | No | 외기 습도, percent |
| `extra` | JSONB | No | 확장 기상값. 예: 일사량, 풍속, 날씨 코드 |
| `source` | Text | Yes | API 출처. 예: `kma`, `openweather` |
| `measured_at` | Timestamptz | Yes | 관측 시각 |
| `created_at` | Timestamptz | Yes | 서버 수신/저장 시각 |

Constraints:

- `region`은 `stores.region`과 같은 문자열 체계를 사용한다.
- `temperature`, `humidity`는 자주 조회하므로 컬럼으로 유지한다.
- `solar_radiation`, `wind_speed`, weather code 등 확장 기상값은 `extra`에 둔다.
- 1시간 주기 수집을 전제로 한다.
- hypertable partition key는 `measured_at`이다. TimescaleDB 제약에 맞춰 PK는 `(measured_at, id)`로 둔다.

### control_policies

자동 제어 알고리즘이 사용할 매장/에어컨별 정책이다. MVP에서는 목표 온도 범위, 자동제어 모드, 명령 최소 간격만 확정하고, 복잡한 절감/쾌적도 알고리즘 파라미터는 `parameters` JSONB에 보관한다.

| Column | Type | Required | Notes |
| --- | --- | --- | --- |
| `id` | UUID v7 | Yes | Primary key |
| `store_id` | UUID v7 | Yes | FK to `stores.id` |
| `aircon_id` | UUID v7 | No | FK to `aircons.id`. null이면 매장 기본 정책 |
| `name` | Text | Yes | 정책 표시명. 예: `기본 자동제어` |
| `mode` | Text | Yes | `AUTO_CONTROL`, `MONITOR_ONLY` |
| `status` | Text | Yes | `ACTIVE`, `INACTIVE`, `ARCHIVED` |
| `min_target_temp` | Numeric | Yes | 허용 최저 목표 온도, Celsius |
| `max_target_temp` | Numeric | Yes | 허용 최고 목표 온도, Celsius |
| `default_target_temp` | Numeric | Yes | 기본 목표 온도, Celsius |
| `temperature_deadband_c` | Numeric | Yes | 잦은 on/off 방지를 위한 온도 여유폭 |
| `min_command_interval_seconds` | Integer | Yes | 같은 에어컨에 명령을 다시 보낼 최소 간격 |
| `business_hours_only` | Boolean | Yes | 영업시간 안에서만 자동제어할지 여부 |
| `parameters` | JSONB | No | 알고리즘 확장 파라미터 |
| `created_at` | Timestamptz | Yes | 생성 시각 |
| `updated_at` | Timestamptz | Yes | 수정 시각 |

Constraints:

- `mode`는 `AUTO_CONTROL`, `MONITOR_ONLY` 중 하나다.
- `status`는 `ACTIVE`, `INACTIVE`, `ARCHIVED` 중 하나다.
- `min_target_temp <= default_target_temp <= max_target_temp`
- `temperature_deadband_c > 0`
- `min_command_interval_seconds >= 0`
- 같은 store에는 active 기본 정책(`aircon_id is null`)을 1개만 둔다.
- 같은 aircon에는 active aircon-specific 정책을 1개만 둔다.
- `aircon_id`가 있으면 해당 aircon의 `store_id`는 `control_policies.store_id`와 같아야 한다. DB constraint만으로 어려우면 정책 생성/수정 서비스 로직에서 검증한다.

### dashboard_ac_control_requests

내부 웹 대시보드에서 운영자가 에어컨 조작을 요청한 기록이다.

이 테이블은 "누가, 어디의, 어떤 에어컨을, 어떤 payload로, 언제 조작했는지"를 남긴다. 실제 MQTT/IR 명령 발행과 ACK/실패 상태는 `device_commands`에 남긴다.

| Column | Type | Required | Notes |
| --- | --- | --- | --- |
| `id` | UUID v7 | Yes | Primary key |
| `store_id` | UUID v7 | Yes | FK to `stores.id`. 조작 대상 매장 |
| `aircon_id` | UUID v7 | Yes | FK to `aircons.id`. 조작 대상 에어컨 |
| `member_id` | UUID v7 | Yes | FK to `members.id`. 대시보드에서 조작한 사용자 |
| `payload` | JSONB | Yes | 대시보드에서 요청한 에어컨 조작 payload |
| `created_at` | Timestamptz | Yes | 요청 생성 시각 |

Design rationale:

- `device_commands`는 장치로 실제 발행된 명령과 ACK 상태를 추적하는 테이블이다.
- `dashboard_ac_control_requests`는 대시보드 사용자의 조작 의도를 별도로 모아 보는 테이블이다.
- MVP에서는 IP, user agent, request id까지 넣지 않는다. 파일럿 전 보안 감사가 필요해지면 이 테이블에 감사 필드를 추가하거나 별도 audit table을 둔다.

Constraints:

- `aircon_id`가 가리키는 aircon의 `store_id`는 `dashboard_ac_control_requests.store_id`와 같아야 한다.
- `member_id`는 요청 시점에 대시보드 접근 권한이 있는 사용자여야 한다. DB constraint만으로 어렵다면 API service layer에서 검증한다.
- `payload`는 대시보드 API contract의 에어컨 조작 request shape을 기준으로 검증한다.

### device_commands

서버가 허브/노드/에어컨으로 발행하는 실제 tempio MQTT 명령 로그다. 기존 에어컨 전용 `control_commands`보다 넓은 범위로, IR 제어와 노드 설정, 테스트, 허브 상태 조회를 모두 담는다.

| Column | Type | Required | Notes |
| --- | --- | --- | --- |
| `id` | UUID v7 | Yes | Primary key |
| `decision_id` | UUID v7 | No | FK to `control_decisions.id`. 자동 판단 참조 |
| `aircon_id` | UUID v7 | No | FK to `aircons.id`. `IR_SEND`, `IR_TIMING` 대상 |
| `node_id` | UUID v7 | No | FK to `nodes.id`. 노드 대상 명령 |
| `hub_id` | UUID v7 | No | FK to `hubs.id`. 허브 대상 명령 |
| `member_id` | UUID v7 | No | FK to `members.id`. 수동 명령 실행자 |
| `command_type` | Text | Yes | `IR_SEND`, `IR_TIMING`, `SET_INTERVAL`, `RESET_NODE`, `TEST`, `HUB_STATUS` |
| `payload` | JSONB | Yes | 명령 타입별 상세 payload |
| `source` | Text | Yes | `AUTO`, `MANUAL`, `SYSTEM` |
| `status` | Text | Yes | `PENDING`, `SENT`, `ACKED`, `FAILED`, `EXPIRED` |
| `sent_at` | Timestamptz | No | MQTT 발행 시각 |
| `acked_at` | Timestamptz | No | ACK 수신 시각 |
| `expires_at` | Timestamptz | No | ACK 대기 만료 시각 |
| `error_message` | Text | No | 실패 사유 |
| `created_at` | Timestamptz | Yes | 생성 시각 |

`command_type`별 payload:

| Command type | Payload | Meaning |
| --- | --- | --- |
| `IR_SEND` | `{ "power": "...", "temp": 24, "mode": "...", "fan": "...", "swing": "..." }` | 에어컨 IR 제어 |
| `IR_TIMING` | `{ "timings": [...] }` | raw IR 학습/디버그 |
| `SET_INTERVAL` | `{ "interval_sec": 30 }` | 센서 주기 변경 |
| `RESET_NODE` | `{ "level": 0 }` | soft reset/NVS 초기화/factory reset |
| `TEST` | `{ "led": true }` | LED 점멸 등 테스트 |
| `HUB_STATUS` | `{}` | 허브 상태 조회 |

Constraints:

- `command_type`은 tempio MQTT 프로토콜의 실제 명령 타입과 맞춘다.
- `source = AUTO`이면 `decision_id`가 있어야 한다.
- `source = MANUAL`이면 `member_id`가 있어야 한다.
- `IR_SEND`, `IR_TIMING`은 `aircon_id`가 있어야 한다.
- `SET_INTERVAL`, `RESET_NODE`, `TEST`는 `node_id`가 있어야 한다.
- `HUB_STATUS`는 `hub_id`가 있어야 한다.
- `status = ACKED`이면 `acked_at`이 있어야 한다.
- `status = SENT` 또는 `ACKED`이면 `sent_at`이 있어야 한다.

### control_decisions

자동 제어 알고리즘이 매 사이클 내린 판단 기록이다. 실제 명령을 발행하지 않은 `MAINTAIN` 판단까지 남겨 나중에 "왜 안 껐는지"를 디버깅할 수 있게 한다.

| Column | Type | Required | Notes |
| --- | --- | --- | --- |
| `id` | UUID v7 | Yes | Primary key |
| `store_id` | UUID v7 | Yes | FK to `stores.id` |
| `aircon_id` | UUID v7 | Yes | FK to `aircons.id` |
| `policy_id` | UUID v7 | Yes | FK to `control_policies.id` |
| `cycle_at` | Timestamptz | Yes | 판단 시각 |
| `input_indoor_temp` | Numeric | Yes | 입력 실내 온도 |
| `input_outdoor_temp` | Numeric | No | 입력 외기 온도 |
| `input_humidity` | Numeric | No | 입력 습도 |
| `target_temp` | Numeric | Yes | 정책 범위 안에서 결정한 목표 온도 |
| `decided_action` | Text | Yes | `MAINTAIN`, `COOL_ON`, `COOL_OFF`, `FAN_ONLY`, `HEAT_ON`, `ADJUST_TEMP` |
| `decided_temp` | Numeric | No | 설정할 온도. `ADJUST_TEMP` 시 사용 |
| `reasoning` | JSONB | Yes | 판단 근거. 예: delta, trend, 외기 영향 |
| `command_issued` | Boolean | Yes | 실제 명령 발행 여부 |
| `created_at` | Timestamptz | Yes | 생성 시각 |

Constraints:

- `decided_action`은 `MAINTAIN`, `COOL_ON`, `COOL_OFF`, `FAN_ONLY`, `HEAT_ON`, `ADJUST_TEMP` 중 하나다.
- `decided_action = ADJUST_TEMP`이면 `decided_temp`가 있어야 한다.
- `command_issued = true`이면 이후 `device_commands.decision_id`로 연결되는 명령이 있어야 한다.
- `policy_id`는 non-null FK다. 자동 판단은 항상 어떤 정책을 기준으로 내려졌는지 남긴다.

### comfort_feedback

앱에서 사용자가 누른 "너무 더워요", "너무 추워요", "자동제어 중지" 요청 로그다.

특정 에어컨이나 센서값에 묶지 않는다. 누가 언제 어떤 요청을 눌렀는지만 남긴다.

Design rationale:

- 이 기능은 앱 리모컨이 아니라 매장 사용자 요청 로그다.
- 특정 에어컨, 센서 측정값, 처리 상태를 연결하면 quick action보다 DB 모델이 먼저 복잡해진다.
- 자동제어 중지는 온도 직접 제어가 아니라 사용자의 개입 요청으로 기록한다.
- 자동제어가 피드백을 참고하더라도 판단 근거는 `control_decisions.reasoning`에 남기고, 실제 명령은 `device_commands`에 남긴다.

### settings_update_events

모바일 Settings에서 사용자가 변경한 설정 중 Recent Events에 사용자-facing 이력으로 보여줘야 하는 이벤트를 저장한다. MVP에서는 목표 온도 범위 변경만 저장한다.

| Column | Type | Required | Notes |
| --- | --- | --- | --- |
| `id` | UUID v7 | Yes | Primary key |
| `store_id` | UUID v7 | Yes | FK to `stores.id` |
| `event_type` | Text | Yes | 현재 허용값: `target_temperature_updated` |
| `payload` | JSONB | Yes | 예: `{ "min_target_temp": 24, "max_target_temp": 27 }` |
| `created_at` | Timestamptz | Yes | 생성 시각 |

Design rationale:

- `control_policies`는 현재 설정값을 보관하고, 이 테이블은 앱에 보여줄 설정 변경 이력을 보관한다.
- Recent Events 응답에서는 이 테이블명을 그대로 노출하지 않고 `target_temperature_updated` 이벤트로 변환한다.
- 모든 설정 변경을 무조건 이 테이블에 넣지는 않는다. 사용자에게 최근 조치로 보여줄 필요가 있는 설정만 저장한다.

| Column | Type | Required | Notes |
| --- | --- | --- | --- |
| `id` | UUID v7 | Yes | Primary key |
| `store_id` | UUID v7 | Yes | FK to `stores.id` |
| `member_id` | UUID v7 | Yes | FK to `members.id`. 피드백 작성자 |
| `feedback_type` | Text | Yes | `TOO_HOT`, `TOO_COLD`, `PAUSE_AUTOMATION` |
| `created_at` | Timestamptz | Yes | 생성 시각 |

Constraints:

- `feedback_type`은 `TOO_HOT`, `TOO_COLD`, `PAUSE_AUTOMATION` 중 하나다.
- `store_id`는 피드백 작성 시점에 사용자가 접근 가능한 active membership의 매장이어야 한다.

## Authorization Model

권한 판단은 세 단계로 나눈다.

1. Platform admin: `members.is_platform_admin`
2. Store membership: `memberships.store_role`
3. Membership state: `memberships.status`

`is_platform_admin`은 서비스 운영자 권한이다. 특정 매장의 owner 권한과 동일하게 취급하지 않는다.

`store_role`은 매장 데이터 접근과 운영 기능 권한을 결정한다.

`status = archived`인 membership은 접근 권한을 주지 않는다.

## Recent Events Derived Read Model

MVP에서는 별도 `control_events` 테이블 없이 recent events API를 시작할 수 있다.

앱의 `GET /api/v1/mobile/recent-events` 응답은 원천 테이블을 그대로 노출하지 않고, API service layer에서 user-facing `RecentEvent` read model로 파생 생성한다.

### Event source candidates

| Source table | Source condition | Derived event |
| --- | --- | --- |
| `control_decisions` | 자동제어 판단 생성 | 앱에 직접 노출하지 않음. 자동제어 판단은 내부 판단 로그로 유지 |
| `device_commands` | 명령 ACK | 운영자/자동제어 명령 적용 결과. 어떤 설정을 몇 도로 넣었는지 보여줌. 앱에는 raw ACK나 command id를 노출하지 않음 |
| `comfort_feedback` | 너무 더워요/너무 추워요/자동제어 중지 요청 | `comfort_feedback_reflected`, `automation_pause_reflected` |
| `settings_update_events` | 목표 온도 범위 변경 | `target_temperature_updated`. 예: 목표 온도 24~27도로 설정 |

`comfort_feedback`은 앱 quick action의 원천 테이블이다. Recent Events 응답에서는 이 테이블을 그대로 노출하지 않고 user-facing event로 변환한다.

### RecentEvent DTO

API 응답 직전에는 source별 row를 다음 형태로 맞춘다.

| Field | Meaning |
| --- | --- |
| `id` | 안정적인 파생 id. 예: `device_commands:{id}` |
| `event_type` | 앱에 노출할 이벤트 타입 |
| `created_at` | 정렬 기준 시각 |
| `location` | 영향을 받은 위치/에어컨 표시명. 없으면 null |
| `action` | 앱에 노출할 동작 이름 |
| `status` | 앱에 노출할 상태. MVP 우선값: `reflected`, `configured`, `applied` |
| `title` | 사용자-facing 제목 |
| `body` | 사용자-facing 설명 |
| `detail_rows` | bottom sheet에 표시할 label/value 목록 |

예시:

```json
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
```

원천 테이블 정보인 `source_type`, `source_id`는 앱 응답 필드로 직접 노출하지 않는다. 서버 내부에서는 파생 id와 cursor 생성을 위해 원천 정보를 사용한다.

### Query and pagination

1. 요청 cursor가 없으면 각 source table에서 최신 row를 source별 limit보다 넉넉히 조회한다.
2. 요청 cursor가 있으면 `(created_at, source_type, source_id)`보다 이전 row만 조회한다.
3. source별 row를 `RecentEvent` DTO로 변환한다.
4. 모든 DTO를 `created_at desc`, `source_type asc`, `source_id asc`로 stable sort한다.
5. 요청 `limit`만큼 잘라 응답한다.
6. 다음 page가 있으면 마지막 item의 `(created_at, source_type, source_id)`를 cursor로 인코딩한다.

파생 id는 원천 테이블명과 원천 row id를 조합한다. 이렇게 하면 별도 event row 없이도 같은 source row는 항상 같은 event id를 가진다.

### Rules

- 앱 recent events에는 raw ACK payload, command id, webhook 상태, 내부 운영 링크를 노출하지 않는다.
- `device_commands`는 내부 디버깅/ACK 확인의 원천이고, recent events에서는 사용자에게 의미 있는 문장으로 변환한다.
- 내부 MQTT command 상태인 `PENDING`, `SENT`, `EXPIRED`는 앱에 그대로 노출하지 않는다.
- `control_decisions.reasoning`은 내부 판단 근거로 보관하고, recent events에 직접 노출하지 않는다.
- 더워요/추워요/자동제어 중지 요청은 "요청 반영" 상태로 보여준다.
- 자동제어 적용 이벤트는 `device_commands.payload.temp` 등 사용자-facing payload 값을 이용해 어떤 설정을 몇 도로 넣었는지 보여준다.
- 목표 온도 변경은 recent events에 보여준다. 정확한 변경 이력을 만들려면 temperature-range update 시점에 설정 변경 이벤트를 별도 저장해야 한다.
- 같은 사용자 행동이 여러 원천 row를 만들면 하나만 recent event로 노출할지 결정한다.

### When to add a real event table

다음 조건 중 하나가 생기면 `control_events` 또는 `recent_events` 저장 테이블을 추가한다.

- 이벤트 문구와 payload를 생성 당시 상태 그대로 보존해야 한다.
- 앱/대시보드/알림이 같은 event id를 장기 참조해야 한다.
- Slack, push, 운영 검토 상태 같은 workflow가 이벤트에 붙는다.
- source table이 늘어나 파생 query 성능이나 pagination 안정성이 문제가 된다.
- event를 삭제/숨김/읽음 처리해야 한다.

## Coverage Review

### 현재 설계가 담는 것

`../mobile-app` 문서 기준으로 다음 요구는 현재 설계가 담는다.

- Google/Kakao/Naver/Apple 소셜 로그인 기반 내부 사용자 식별
- 소셜 로그인 후 active membership 여부 판단
- active membership이 없을 때 invite code로 membership 생성
- access token refresh를 위한 refresh token 저장/폐기
- 앱 secure storage에 저장할 `member_id`, `store_id`, `role`, token의 서버 근거
- 매장명, 주소, 지역, 매장 종류, 에어컨 수, 면적, 영업시간 기본값
- 매장 운영/온보딩 상태
- owner/staff/manager/viewer 권한의 DB 기준
- 매장별 에어컨, 허브, 센서 노드, IR 노드 등록 기준
- 실내 온습도 현재값/히스토리의 서버 저장 기준
- 자동 제어 정책의 목표 온도 범위와 모드
- 수동 에어컨 제어 명령과 ACK 상태 추적 기준
- "너무 더워요/너무 추워요/자동제어 중지" 요청 저장 기준

`../web-dashboard` 문서 기준으로 다음 요구는 현재 설계가 일부 담는다.

- 플랫폼 관리자 여부를 `members.is_platform_admin`으로 표현
- 매장 목록/상세의 기준 엔티티인 `stores`
- 매장별 권한 판단의 기준인 `memberships`
- 매장 상세의 디바이스 상태 기준인 `hubs`, `nodes`, `device_status_logs`
- 자동 제어 정책 기준인 `control_policies`
- 대시보드에서 누가 어느 매장의 어떤 에어컨을 어떤 payload로 조작했는지 남기는 `dashboard_ac_control_requests`
- 대시보드 수동 제어 명령 로그의 기준인 `device_commands`
- 자동 제어 판단 이력의 기준인 `control_decisions`

### 부분 충돌 또는 문서 동기화 필요

다음은 sibling 문서와 현재 결정이 다르다.

| 항목 | sibling 문서 | 현재 결정 |
| --- | --- | --- |
| Social provider | mobile 문서 대부분은 Google/Kakao/Naver | 현재 DB는 Kakao/Naver/Google/Apple |
| Account table | mobile은 `user_accounts` + `social_identities` 분리 | MVP에서는 `members`에 `oauth_provider`, `oauth_subject`를 직접 둠 |
| Store role | mobile DB 문서는 `owner/manager/staff` | 현재 DB는 `owner/manager/staff/viewer` |
| Invite uses | mobile 문서는 `max_uses`, `used_count`, `status` | 현재 DB는 일회용 `used_at`, `revoked_at`, `expires_at` |
| Invite issuer | mobile 문서는 owner/manager staff invite 가능성을 언급 | 현재 정책은 platform admin만 초대 생성 |
| Dashboard auth | web dashboard 문서는 Supabase Auth + Google OAuth + email allowlist | 현재 결정은 Supabase Google OAuth + `members.is_platform_admin` 기반 운영자 모델. 첫 로그인 전 admin email을 pending row로 seed하고 첫 로그인 때 실제 Supabase `sub`로 바인딩 |
| Command table | sibling 문서는 `control_commands` 표현을 사용 | 현재 DB는 tempio 프로토콜 기준 `device_commands` |
| Zone/AC profile | mobile approved draft는 zone/AC tile을 강조 | `1 AC = 1 zone`은 강제하지 않음. MVP는 `aircons.name`, `aircons.install_location`, `nodes.name`으로 표시 |
| Legacy PIN flow | approved mobile auth draft에는 PIN setup/login이 남아 있음 | 최신 MVP는 소셜 로그인 + invite code로 덮어씀. PIN credential은 구현하지 않음 |

이 항목들은 DB 설계가 틀렸다는 뜻이 아니라, 기존 앱/대시보드 문서를 새 정책에 맞춰 수정하거나 후속 테이블을 추가해야 한다는 뜻이다.

### Dashboard admin auth decision

대시보드 admin 권한은 별도 `dashboard_admins` 테이블이나 env allowlist가 아니라 기존 `members.is_platform_admin`으로 판단한다.

구현 흐름:

- 운영자가 DB seed/manual SQL로 admin email row를 미리 만든다.
- 선등록 row는 `oauth_provider = 'google'`, `oauth_subject = 'pending:<email>'`, `is_platform_admin = true`, `status = 'active'`를 가진다.
- 대시보드는 Supabase Auth + Google OAuth로 로그인한다.
- FastAPI는 전달받은 Supabase access token의 JWT signature, issuer, audience, expiry를 검증한다.
- FastAPI는 token claim의 verified email과 Supabase `sub`를 읽는다.
- 먼저 `oauth_provider = 'google'`, `oauth_subject = <supabase_sub>`, `is_platform_admin = true`, `status = 'active'`인 member를 찾는다.
- 없으면 같은 email의 pending admin row를 찾고, 같은 transaction에서 `oauth_subject`를 실제 Supabase `sub`로 갱신한다.
- 이후 로그인부터는 email이 아니라 실제 `oauth_provider + oauth_subject` 조합으로 admin member를 찾는다.
- pending row가 없거나 `is_platform_admin = false`이거나 `status != 'active'`이면 403을 반환한다.
- dashboard command mutation은 인증된 `members.id`를 `dashboard_ac_control_requests.member_id`와 `device_commands.member_id`에 기록한다.

### 현재 설계가 담지 않는 것

다음은 `../mobile-app`과 `../web-dashboard` 문서가 요구하지만 현재 16개 테이블에 없다.

| 요구 | 필요한 테이블 후보 | 이유 |
| --- | --- | --- |
| 구역/AC 타일 | 후속 `store_zones` 후보 | MVP 필수는 아님. `aircons.name`, `aircons.install_location`, `nodes.name`으로 시작하고, 구역이 에어컨과 독립적으로 관리될 때 추가 |
| 최근 조치 저장형 이벤트 | `control_events` 또는 user-facing event table | MVP는 파생 read model로 시작 가능. 이벤트 payload 보존, 알림/운영 workflow, pagination 성능이 필요해지면 추가 |
| 절감 추정 저장형 입력/결과 | `store_energy_assumptions`, `savings_estimates`, `savings_events` | 현재 DB로 계산형 추정은 가능. 숫자 재현성, 감사, 근거 이벤트 고정이 필요해질 때 저장형 테이블 추가 |
| 실측 전력량 확장 | `energy_meters`, `energy_readings` | Runwise research의 파일럿/제품 단계 |
| 대시보드 명령 보안 감사 확장 | `dashboard_ac_control_requests` 감사 필드 또는 별도 audit table | MVP는 누가/어디/어떤 에어컨/payload/created_at만 저장. IP, user agent, request id는 파일럿 전 보강 |
| dashboard auth audit 확장 | `dashboard_ac_control_requests` 감사 필드 또는 별도 audit table | 현재 admin 권한은 `members.is_platform_admin`으로 해결. IP, user agent, request id, email snapshot은 파일럿 전 보강 |

## Follow-up Decisions

현재 병합 초안 이후 결정해야 할 항목:

- mobile 문서의 `user_accounts`/`social_identities` 분리안을 유지할지, 현재 `members` 단일 테이블로 앱 문서를 갱신할지
- staff invite를 platform admin만 만들게 둘지, owner/manager가 만들 수 있게 확장할지
- `viewer` role을 모바일/대시보드 문서에도 반영할지
- business hours를 `stores.business_hours` JSONB로 유지할지, 정책/절감 계산 때문에 별도 테이블로 분리할지
- `stores.aircon_count`와 active `aircons` 개수가 다를 때 어떤 값을 대시보드/절감 추정의 기준으로 쓸지
- `dashboard_ac_control_requests`에 IP, user agent, request id를 직접 추가할지, 별도 audit table로 둘지
- `device_status_logs.device_id` 폴리모픽 구조를 그대로 둘지, 허브/노드 상태 로그를 물리적으로 분리할지
- `store_zones`는 MVP 이후에도 실제로 필요한지, `aircons.name`, `aircons.install_location`, `nodes.name`으로 계속 충분한지 검증할지
- 절감 추정을 계산형 API로 시작한 뒤, 언제 `savings_events`/`savings_estimates` 저장형 구조로 전환할지

## Initial Migration Order

현재 확정된 16개 테이블만 구현한다면 순서는 다음이 적절하다.

1. `members`
2. `stores`
3. `aircons`
4. `hubs`
5. `nodes`
6. `memberships`
7. `store_invitations`
8. `refresh_tokens`
9. `sensor_readings`
10. `device_status_logs`
11. `weather_readings`
12. `control_policies`
13. `comfort_feedback`
14. `dashboard_ac_control_requests`
15. `control_decisions`
16. `device_commands`
17. `settings_update_events`

`control_decisions.policy_id`는 non-null FK로 둔다. 따라서 실제 migration에서도 `control_policies`를 먼저 만들고, 자동 판단 생성 시 항상 적용 정책을 함께 기록한다.

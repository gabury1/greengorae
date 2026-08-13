# DB Physical Schema Decisions

작성일: 2026-06-06
상태: 확정. 이 문서는 migration 구현 전 nullable, 자료형, default, constraint를 확정하기 위한 결정표이며 `migrations/versions/20260606_0001_mvp_schema.py`에 반영했다.

## 원칙

이 문서는 `docs/database/web-app-db-design.md`의 제품 설계를 바로 SQL로 확정하지 않는다.

각 항목은 다음 상태 중 하나를 가진다.

| Status | Meaning |
| --- | --- |
| `제안` | 현재 설계 문서를 바탕으로 한 구현 후보. 아직 확정 아님 |
| `확정` | 사용자 확인 완료. migration 반영 가능 |
| `확인 필요` | 구현 전 질문 필요 |

## 전체 확인 필요 항목

| 항목 | 제안 | Why | Status |
| --- | --- | --- | --- |
| UUID 생성 | 애플리케이션에서 UUID v7 생성, DB default 없음 | Supabase/Postgres extension 의존을 줄이고 테스트가 단순함 | 확정 |
| Timestamp type | 모든 로그/이벤트/만료/측정 시각 컬럼 `timestamptz` | 서버/앱/Supabase/외부 API timezone 차이를 DB에 안전하게 저장. 반복 영업시간 같은 local time은 예외 | 확정 |
| `created_at` default | DB `now()` default | insert 경로가 여러 개여도 생성 시각 누락 방지 | 확정 |
| `updated_at` 처리 | DB default `now()`, update 시 app/service가 갱신, DB trigger 없음 | service/usecase 코드에서 수정 시각 갱신이 명확하고 trigger 복잡도를 피함 | 확정 |
| Enum 구현 | Postgres enum type 대신 `text + check constraint` | MVP에서 값 변경이 쉬움. enum type은 변경 migration이 번거로움 | 확정 |
| FK delete policy | 모든 FK `ON DELETE NO ACTION` | hard delete를 일반 플로우로 쓰지 않고, 참조 데이터가 있으면 삭제를 막아 운영 로그/판단/사용자 행동/장치 데이터를 보호 | 확정 |
| Numeric precision | 온도 `numeric(5,2)`, 습도 `numeric(5,2)`, 면적 `numeric(10,2)`, 전력 `numeric(10,2)`, 정수 계열 `integer` | 소수 표시/계산 안정성과 정수 데이터 구분 | 확정 |
| JSONB default | optional JSONB는 nullable, required JSONB는 not null, 모두 default 없음/내부 DB check 없음 | 유연성을 유지하면서 null과 빈 객체를 구분하고 누락 버그를 숨기지 않음 | 확정 |
| Timescale PK | hypertable/partition 시계열 테이블은 `(time_column, id)` composite primary key | TimescaleDB/Postgres partition unique index 제약에 맞고, MVP에서 시계열 row를 다른 테이블이 FK로 참조하지 않음 | 확정 |
| Supabase PG version | 프로젝트 생성 후 Postgres version과 `timescaledb` availability 확인 | 로컬은 TimescaleDB PG15로 개발/검증. Supabase PG15 + Timescale 가능이면 hypertable, PG17/불가이면 native partition 또는 `pg_partman` 대체 | 확정 |

## Type 후보

| Logical type | Physical type 후보 | Notes |
| --- | --- | --- |
| UUID v7 | `uuid` | 값은 app에서 생성 |
| Text | `text` | 길이 제한은 API validation에서 먼저 처리 |
| Boolean | `boolean` | 필요한 경우 DB default 지정 |
| Integer | `integer` | 카운트/초/퍼센트 |
| Date | `date` | 생년월일 |
| Timestamptz | `timestamptz` | 모든 시각 |
| JSONB | `jsonb` | 확장 payload |
| Temperature | `numeric(5,2)` | 예: -99.99 ~ 999.99 |
| Humidity percent | `numeric(5,2)` | 0.00 ~ 100.00 check 후보 |
| Area m2 | `numeric(10,2)` | 매장 면적 |
| kW | `numeric(10,2)` | 정격 소비전력 |

## Tables

### members

| Column | Type 후보 | Nullable 후보 | Default 후보 | Constraint 후보 | Why | Status |
| --- | --- | --- | --- | --- | --- | --- |
| `id` | `uuid` | no | 없음 | PK | app UUID v7 | 확정 |
| `email` | `text` | yes | 없음 | unique 없음 | 소셜 provider 이메일은 변경/비공개/중복 가능. 로그인 식별자로 쓰지 않음 | 확정 |
| `name` | `text` | no | 없음 | - | 앱 표시 이름 | 확정 |
| `phone` | `text` | yes | 없음 | - | optional profile. 소셜 provider가 안 줄 수 있음 | 확정 |
| `birthdate` | `date` | yes | 없음 | - | optional profile. 소셜 provider가 안 줄 수 있음 | 확정 |
| `gender` | `text` | yes | 없음 | check 없음 | provider마다 값 체계가 다를 수 있어 DB에서는 제한하지 않음 | 확정 |
| `region` | `text` | yes | 없음 | - | 사용자 지역은 필수 기능 아님 | 확정 |
| `oauth_provider` | `text` | no | 없음 | check `kakao/google/apple` | 로그인 식별자 일부. provider 오타 방지 | 확정 |
| `oauth_subject` | `text` | no | 없음 | `unique(oauth_provider, oauth_subject)` | 로그인 식별자 일부 | 확정 |
| `is_platform_admin` | `boolean` | no | `false` | - | 플랫폼 운영자 권한. seed/manual SQL/운영자 전용 API로만 true 부여 | 확정 |
| `status` | `text` | no | `active` | check `active/suspended` | 정상/운영 정지 상태. 탈퇴는 `withdrawn_at`으로 분리 | 확정 |
| `withdrawn_at` | `timestamptz` | yes | 없음 | - | 탈퇴 여부와 탈퇴 시각을 함께 표현 | 확정 |
| `terms_agreed_at` | `timestamptz` | yes | 없음 | - | 약관 미동의 상태 표현 가능 | 확정 |
| `privacy_agreed_at` | `timestamptz` | yes | 없음 | - | 개인정보 동의 시각 | 확정 |
| `marketing_opt_in` | `boolean` | no | `false` | - | 명시 동의 전 기본 미동의 | 확정 |
| `created_at` | `timestamptz` | no | `now()` | - | 생성 시각 누락 방지 | 확정 |
| `updated_at` | `timestamptz` | no | `now()` | - | 수정 시각 | 확정 |

Table constraints:

- `unique(oauth_provider, oauth_subject)` 확정
- Dashboard admin 선등록 row는 `oauth_provider = 'google'`, `oauth_subject = 'pending:<email>'`, `is_platform_admin = true`, `status = 'active'`를 사용한다.
- Supabase Google OAuth 첫 로그인 후 verified email이 pending row와 일치하면 같은 transaction에서 `oauth_subject`를 실제 Supabase `sub`로 갱신한다.
- `oauth_provider = 'admin'` 같은 synthetic provider 값은 쓰지 않는다.
- `email` unique constraint가 없으므로 같은 email의 active pending admin row가 2개 이상 생기지 않도록 seed/manual SQL runbook에서 관리한다.

### stores

| Column | Type 후보 | Nullable 후보 | Default 후보 | Constraint 후보 | Why | Status |
| --- | --- | --- | --- | --- | --- | --- |
| `id` | `uuid` | no | 없음 | PK | app UUID v7 | 확정 |
| `name` | `text` | no | 없음 | unique 없음 | 같은 이름 매장이 여러 개 있을 수 있음 | 확정 |
| `address` | `text` | no | 없음 | unique 없음 | 원문 주소 중복 가능. 정제 주소/좌표는 후속 | 확정 |
| `region` | `text` | no | 없음 | - | 필터/통계/날씨 연동 키 | 확정 |
| `store_type` | `text` | no | 없음 | check 없음 | PC방/카페/음식점 등 값이 바뀔 수 있어 MVP에서는 유연하게 둠 | 확정 |
| `status` | `text` | no | `ONBOARDING` | check `ACTIVE/INACTIVE/ONBOARDING/ARCHIVED` | 신규 매장 기본 온보딩 | 확정 |
| `floor_area_m2` | `numeric(10,2)` | yes | 없음 | `> 0` if not null | 면적 미입력 가능 | 확정 |
| `aircon_count` | `integer` | no | `0` | `aircon_count >= 0` | 초기 입력/추정값. 실제 등록된 active aircons 개수와 다를 수 있음 | 확정 |
| `business_hours` | `jsonb` | yes | 없음 | - | MVP에서는 구조 변화 가능성 큼 | 확정 |
| `created_at` | `timestamptz` | no | `now()` | - | 생성 시각 | 확정 |
| `updated_at` | `timestamptz` | no | `now()` | - | 수정 시각 | 확정 |

### aircons

| Column | Type 후보 | Nullable 후보 | Default 후보 | Constraint 후보 | Why | Status |
| --- | --- | --- | --- | --- | --- | --- |
| `id` | `uuid` | no | 없음 | PK | app UUID v7 | 확정 |
| `store_id` | `uuid` | no | 없음 | FK `stores.id` | 매장 소속 필수 | 확정 |
| `name` | `text` | no | 없음 | `unique(store_id, name)` | 같은 매장 안에서 표시명 중복 방지 | 확정 |
| `brand` | `text` | no | 없음 | - | 펌웨어 IR 설정과 연동 | 확정 |
| `protocol` | `text` | no | 없음 | check 없음 | IR 프로토콜 코드. 값 목록은 펌웨어 연동에 맞춰 유연하게 둠 | 확정 |
| `model` | `text` | yes | 없음 | - | optional | 확정 |
| `rated_kw` | `numeric(10,2)` | yes | 없음 | `> 0` if not null | 절감 추정 후보 입력. 소비전력도 소수 2자리 기준으로 맞춤 | 확정 |
| `install_location` | `text` | yes | 없음 | - | 설치 위치 | 확정 |
| `status` | `text` | no | `ACTIVE` | check `ACTIVE/INACTIVE/MAINTENANCE` | 운영 상태 | 확정 |
| `created_at` | `timestamptz` | no | `now()` | - | 생성 시각 | 확정 |
| `updated_at` | `timestamptz` | no | `now()` | - | 수정 시각 | 확정 |

### hubs

| Column | Type 후보 | Nullable 후보 | Default 후보 | Constraint 후보 | Why | Status |
| --- | --- | --- | --- | --- | --- | --- |
| `id` | `uuid` | no | 없음 | PK | app UUID v7 | 확정 |
| `store_id` | `uuid` | no | 없음 | FK `stores.id` | 매장 소속 필수 | 확정 |
| `name` | `text` | no | 없음 | - | 사람이 보는 장치명 | 확정 |
| `mac_address` | `text` | no | 없음 | unique | 장치 식별 | 확정 |
| `firmware_version` | `text` | no | 없음 | - | 상태/디버그. 값 모르면 service에서 `unknown` 입력 | 확정 |
| `ip_address` | `text` | yes | 없음 | - | 디버그용 | 확정 |
| `status` | `text` | no | `PROVISIONING` | check `ONLINE/OFFLINE/PROVISIONING` | 등록 직후 상태 | 확정 |
| `last_seen_at` | `timestamptz` | yes | 없음 | - | 통신 전 null | 확정 |
| `created_at` | `timestamptz` | no | `now()` | - | 생성 시각 | 확정 |
| `updated_at` | `timestamptz` | no | `now()` | - | 수정 시각 | 확정 |

### nodes

| Column | Type 후보 | Nullable 후보 | Default 후보 | Constraint 후보 | Why | Status |
| --- | --- | --- | --- | --- | --- | --- |
| `id` | `uuid` | no | 없음 | PK | app UUID v7 | 확정 |
| `aircon_id` | `uuid` | no | 없음 | FK `aircons.id` | 노드는 특정 에어컨과 연결 | 확정 |
| `hub_id` | `uuid` | no | 없음 | FK `hubs.id` | 허브 중계 필수 | 확정 |
| `name` | `text` | yes | 없음 | - | 사람이 보는 장치명. 초기 등록 때 없을 수 있음 | 확정 |
| `mac_address` | `text` | no | 없음 | unique | 장치 식별 | 확정 |
| `node_type` | `text` | no | 없음 | check `SENSOR_NODE/IR_NODE` | 노드 역할 | 확정 |
| `firmware_version` | `text` | no | 없음 | - | 상태/디버그. 값 모르면 service에서 `unknown` 입력 | 확정 |
| `install_location` | `text` | yes | 없음 | - | 설치 위치 | 확정 |
| `install_note` | `text` | yes | 없음 | - | 설치/페어링 메모 | 확정 |
| `status` | `text` | no | `PROVISIONING` | check `ONLINE/OFFLINE/PROVISIONING` | 등록 직후 상태 | 확정 |
| `last_seen_at` | `timestamptz` | yes | 없음 | - | 통신 전 null | 확정 |
| `created_at` | `timestamptz` | no | `now()` | - | 생성 시각 | 확정 |
| `updated_at` | `timestamptz` | no | `now()` | - | 수정 시각 | 확정 |

Table constraints 후보:

- partial unique: active/provisioning 상태에서 `unique(aircon_id, node_type)`
- `hub.store_id = aircon.store_id`는 service layer 검증

### memberships

| Column | Type 후보 | Nullable 후보 | Default 후보 | Constraint 후보 | Why | Status |
| --- | --- | --- | --- | --- | --- | --- |
| `id` | `uuid` | no | 없음 | PK | app UUID v7 | 확정 |
| `member_id` | `uuid` | no | 없음 | FK `members.id` | 사용자 연결 | 확정 |
| `store_id` | `uuid` | no | 없음 | FK `stores.id` | 매장 연결 | 확정 |
| `store_role` | `text` | no | 없음 | check `owner/manager/staff/viewer` | 매장 내 권한 | 확정 |
| `status` | `text` | no | `active` | check `active/archived` | soft archive | 확정 |
| `created_at` | `timestamptz` | no | `now()` | - | 생성 시각 | 확정 |
| `updated_at` | `timestamptz` | no | `now()` | - | 수정 시각 | 확정 |

Table constraints 후보:

- `unique(member_id, store_id)`
- 한 회원은 여러 매장에 동시에 active 일 수 있다(다점포 점주·겸직). 과거 partial unique `unique(member_id) where status = 'active'`는 `20260728_0001`에서 제거한다.
- active owner는 매장당 여러 명 가능하다. 과거 partial unique `unique(store_id) where store_role = 'owner' and status = 'active'`는 `20260709_0002`에서 제거한다.

### store_invitations

| Column | Type 후보 | Nullable 후보 | Default 후보 | Constraint 후보 | Why | Status |
| --- | --- | --- | --- | --- | --- | --- |
| `id` | `uuid` | no | 없음 | PK | app UUID v7 | 확정 |
| `store_id` | `uuid` | no | 없음 | FK `stores.id` | 초대 대상 매장 | 확정 |
| `code_hash` | `text` | no | 없음 | unique | 원본 코드 저장 방지 | 확정 |
| `invite_role` | `text` | no | 없음 | check `owner/manager/staff/viewer` | 생성될 membership role | 확정 |
| `expires_at` | `timestamptz` | no | 없음 | - | 만료 필수 | 확정 |
| `revoked_at` | `timestamptz` | yes | 없음 | - | 폐기 전 null | 확정 |
| `used_at` | `timestamptz` | yes | 없음 | - | 사용 전 null | 확정 |
| `created_by_member_id` | `uuid` | yes | 없음 | FK `members.id` | platform admin 추적. 없을 수 있어 nullable | 확정 |
| `created_at` | `timestamptz` | no | `now()` | - | 생성 시각 | 확정 |

### refresh_tokens

| Column | Type 후보 | Nullable 후보 | Default 후보 | Constraint 후보 | Why | Status |
| --- | --- | --- | --- | --- | --- | --- |
| `id` | `uuid` | no | 없음 | PK | JWT `jti`와 동일 | 확정 |
| `member_id` | `uuid` | no | 없음 | FK `members.id` | token owner | 확정 |
| `expires_at` | `timestamptz` | no | 없음 | - | 만료 필수 | 확정 |
| `revoked_at` | `timestamptz` | yes | 없음 | - | active token 표현 | 확정 |
| `created_at` | `timestamptz` | no | `now()` | - | 발급 시각 | 확정 |

Table constraints 후보:

- partial unique: `unique(member_id) where revoked_at is null`

### sensor_readings

| Column | Type 후보 | Nullable 후보 | Default 후보 | Constraint 후보 | Why | Status |
| --- | --- | --- | --- | --- | --- | --- |
| `id` | `uuid` | no | 없음 | composite PK 일부 | app UUID v7 | 확정 |
| `node_id` | `uuid` | no | 없음 | FK `nodes.id` | 센서 노드 연결 | 확정 |
| `temperature` | `numeric(5,2)` | no | 없음 | - | 핵심 센서값 | 확정 |
| `humidity` | `numeric(5,2)` | yes | 없음 | `humidity IS NULL OR humidity BETWEEN 0 AND 100` | 센서 미수집 가능 | 확정 |
| `extra` | `jsonb` | yes | 없음 | - | 확장 센서값 | 확정 |
| `measured_at` | `timestamptz` | no | 없음 | composite PK 일부, hypertable time column | 노드 기준 측정 시각 | 확정 |
| `created_at` | `timestamptz` | no | `now()` | - | 서버 저장 시각 | 확정 |

Table constraints:

- PK: `(measured_at, id)`
- `id`는 애플리케이션 생성 UUID v7
- `node.node_type = SENSOR_NODE`는 service layer 검증

### device_status_logs

| Column | Type 후보 | Nullable 후보 | Default 후보 | Constraint 후보 | Why | Status |
| --- | --- | --- | --- | --- | --- | --- |
| `id` | `uuid` | no | 없음 | composite PK 일부 | app UUID v7 | 확정 |
| `device_type` | `text` | no | 없음 | check `HUB/SENSOR_NODE/IR_NODE` | 폴리모픽 타입 | 확정 |
| `device_id` | `uuid` | no | 없음 | FK 없음 | hub/node 다 가리킴 | 확정 |
| `battery_level` | `integer` | yes | 없음 | `battery_level IS NULL OR battery_level BETWEEN 0 AND 100` | 허브/일부 노드는 배터리 없을 수 있음 | 확정 |
| `rssi` | `integer` | no | 없음 | range check 없음 | BLE RSSI | 확정 |
| `uptime_seconds` | `integer` | no | 없음 | `uptime_seconds >= 0` | 헬스 체크 | 확정 |
| `free_heap` | `integer` | yes | 없음 | `free_heap IS NULL OR free_heap >= 0` | optional debug | 확정 |
| `is_online` | `boolean` | no | 없음 | - | 온라인 여부 | 확정 |
| `recorded_at` | `timestamptz` | no | 없음 | composite PK 일부, hypertable time column | 장치/허브 기준 기록 시각 | 확정 |
| `created_at` | `timestamptz` | no | `now()` | - | 서버 저장 시각 | 확정 |

Table constraints:

- PK: `(recorded_at, id)`
- `id`는 애플리케이션 생성 UUID v7

### weather_readings

| Column | Type 후보 | Nullable 후보 | Default 후보 | Constraint 후보 | Why | Status |
| --- | --- | --- | --- | --- | --- | --- |
| `id` | `uuid` | no | 없음 | composite PK 일부 | app UUID v7 | 확정 |
| `region` | `text` | no | 없음 | - | stores.region과 매칭 | 확정 |
| `temperature` | `numeric(5,2)` | no | 없음 | - | 핵심 기상값 | 확정 |
| `humidity` | `numeric(5,2)` | yes | 없음 | `humidity IS NULL OR humidity BETWEEN 0 AND 100` | 미제공 가능 | 확정 |
| `extra` | `jsonb` | yes | 없음 | - | 확장 기상값 | 확정 |
| `source` | `text` | no | 없음 | check 없음 | API 출처는 바뀔 수 있어 유연하게 둠 | 확정 |
| `measured_at` | `timestamptz` | no | 없음 | composite PK 일부, hypertable time column | 관측 시각 | 확정 |
| `created_at` | `timestamptz` | no | `now()` | - | 서버 저장 시각 | 확정 |

Table constraints:

- PK: `(measured_at, id)`
- `id`는 애플리케이션 생성 UUID v7

### control_policies

| Column | Type 후보 | Nullable 후보 | Default 후보 | Constraint 후보 | Why | Status |
| --- | --- | --- | --- | --- | --- | --- |
| `id` | `uuid` | no | 없음 | PK | app UUID v7 | 확정 |
| `store_id` | `uuid` | no | 없음 | FK `stores.id` | 매장 정책 | 확정 |
| `aircon_id` | `uuid` | yes | 없음 | FK `aircons.id` | null이면 매장 기본 정책 | 확정 |
| `name` | `text` | no | 없음 | - | 표시명 | 확정 |
| `mode` | `text` | no | `AUTO_CONTROL` | check `AUTO_CONTROL/MONITOR_ONLY` | 정책 모드 | 확정 |
| `status` | `text` | no | `ACTIVE` | check `ACTIVE/INACTIVE/ARCHIVED` | 정책 상태 | 확정 |
| `min_target_temp` | `numeric(5,2)` | no | 없음 | range check | 온도 정책 | 확정 |
| `max_target_temp` | `numeric(5,2)` | no | 없음 | range check | 온도 정책 | 확정 |
| `default_target_temp` | `numeric(5,2)` | no | 없음 | range check | 온도 정책 | 확정 |
| `temperature_deadband_c` | `numeric(5,2)` | no | 없음 | `> 0` | 잦은 명령 방지 | 확정 |
| `min_command_interval_seconds` | `integer` | no | 없음 | `min_command_interval_seconds >= 0` | 명령 최소 간격 | 확정 |
| `business_hours_only` | `boolean` | no | `true` | - | 영업시간 내 제어 기본 | 확정 |
| `parameters` | `jsonb` | yes | 없음 | - | 알고리즘 확장 | 확정 |
| `created_at` | `timestamptz` | no | `now()` | - | 생성 시각 | 확정 |
| `updated_at` | `timestamptz` | no | `now()` | - | 수정 시각 | 확정 |

Table constraints 후보:

- `min_target_temp <= default_target_temp <= max_target_temp`
- partial unique: active store default 정책 1개
- partial unique: active aircon-specific 정책 1개
- `aircon.store_id = control_policies.store_id`는 service layer 검증

### comfort_feedback

| Column | Type 후보 | Nullable 후보 | Default 후보 | Constraint 후보 | Why | Status |
| --- | --- | --- | --- | --- | --- | --- |
| `id` | `uuid` | no | 없음 | PK | app UUID v7 | 확정 |
| `store_id` | `uuid` | no | 없음 | FK `stores.id` | 매장 요청 | 확정 |
| `member_id` | `uuid` | no | 없음 | FK `members.id` | 누가 눌렀는지 | 확정 |
| `feedback_type` | `text` | no | 없음 | check `TOO_HOT/TOO_COLD/PAUSE_AUTOMATION` | 요청 타입 | 확정 |
| `created_at` | `timestamptz` | no | `now()` | - | 누른 시각 | 확정 |

Why:

- 사용자가 정한 대로 체감/중지 요청만 저장한다.
- 에어컨 id, status, 처리 결과, 온도 조작값은 넣지 않는다.

### dashboard_ac_control_requests

| Column | Type 후보 | Nullable 후보 | Default 후보 | Constraint 후보 | Why | Status |
| --- | --- | --- | --- | --- | --- | --- |
| `id` | `uuid` | no | 없음 | PK | app UUID v7 | 확정 |
| `store_id` | `uuid` | no | 없음 | FK `stores.id` | 어디의 조작인지 | 확정 |
| `aircon_id` | `uuid` | no | 없음 | FK `aircons.id` | 어떤 에어컨인지 | 확정 |
| `member_id` | `uuid` | no | 없음 | FK `members.id` | 누가 조작했는지 | 확정 |
| `payload` | `jsonb` | no | 없음 | - | 뭘로 조작했는지 | 확정 |
| `created_at` | `timestamptz` | no | `now()` | - | 요청 시각 | 확정 |

Why:

- 사용자가 정한 대로 대시보드 에어컨 조작 감사는 별도 테이블에 모은다.
- IP, user agent, request id는 MVP에서는 제외한다.

### control_decisions

| Column | Type 후보 | Nullable 후보 | Default 후보 | Constraint 후보 | Why | Status |
| --- | --- | --- | --- | --- | --- | --- |
| `id` | `uuid` | no | 없음 | PK | app UUID v7 | 확정 |
| `store_id` | `uuid` | no | 없음 | FK `stores.id` | 판단 대상 매장 | 확정 |
| `aircon_id` | `uuid` | no | 없음 | FK `aircons.id` | 판단 대상 에어컨 | 확정 |
| `policy_id` | `uuid` | no | 없음 | FK `control_policies.id` | 어떤 정책 기준인지 | 확정 |
| `cycle_at` | `timestamptz` | no | 없음 | - | 판단 사이클 시각 | 확정 |
| `input_indoor_temp` | `numeric(5,2)` | no | 없음 | - | 판단 입력 | 확정 |
| `input_outdoor_temp` | `numeric(5,2)` | yes | 없음 | - | 외기 없을 수 있음 | 확정 |
| `input_humidity` | `numeric(5,2)` | yes | 없음 | `input_humidity IS NULL OR input_humidity BETWEEN 0 AND 100` | 습도 없을 수 있음 | 확정 |
| `target_temp` | `numeric(5,2)` | no | 없음 | - | 목표 온도 | 확정 |
| `decided_action` | `text` | no | 없음 | check `MAINTAIN/COOL_ON/COOL_OFF/FAN_ONLY/HEAT_ON/ADJUST_TEMP` | 판단 결과 | 확정 |
| `decided_temp` | `numeric(5,2)` | yes | 없음 | ADJUST_TEMP면 not null | 설정 온도 | 확정 |
| `reasoning` | `jsonb` | no | 없음 | - | 왜 동작했는지 | 확정 |
| `command_issued` | `boolean` | no | `false` | - | 실제 명령 여부 | 확정 |
| `created_at` | `timestamptz` | no | `now()` | - | 저장 시각 | 확정 |

### device_commands

| Column | Type 후보 | Nullable 후보 | Default 후보 | Constraint 후보 | Why | Status |
| --- | --- | --- | --- | --- | --- | --- |
| `id` | `uuid` | no | 없음 | PK | app UUID v7 | 확정 |
| `decision_id` | `uuid` | yes | 없음 | FK `control_decisions.id` | 자동 판단 참조 | 확정 |
| `aircon_id` | `uuid` | yes | 없음 | FK `aircons.id` | IR 대상일 때 필요 | 확정 |
| `node_id` | `uuid` | yes | 없음 | FK `nodes.id` | 노드 명령 대상 | 확정 |
| `hub_id` | `uuid` | yes | 없음 | FK `hubs.id` | 허브 명령 대상 | 확정 |
| `member_id` | `uuid` | yes | 없음 | FK `members.id` | 수동 명령 실행자 | 확정 |
| `command_type` | `text` | no | 없음 | check `IR_SEND/IR_TIMING/SET_INTERVAL/RESET_NODE/TEST/HUB_STATUS` | 실제 MQTT 명령 종류 | 확정 |
| `payload` | `jsonb` | no | 없음 | - | 명령 payload | 확정 |
| `source` | `text` | no | 없음 | check `AUTO/MANUAL/SYSTEM` | 명령 출처 | 확정 |
| `status` | `text` | no | `PENDING` | check `PENDING/SENT/ACKED/FAILED/EXPIRED` | 명령 상태 | 확정 |
| `sent_at` | `timestamptz` | yes | 없음 | `status NOT IN ('SENT', 'ACKED') OR sent_at IS NOT NULL` | 발행 시각 | 확정 |
| `acked_at` | `timestamptz` | yes | 없음 | `status != 'ACKED' OR acked_at IS NOT NULL` | ACK 시각 | 확정 |
| `expires_at` | `timestamptz` | yes | 없음 | - | ACK 만료 시각 | 확정 |
| `error_message` | `text` | yes | 없음 | - | 실패 사유 | 확정 |
| `created_at` | `timestamptz` | no | `now()` | - | 생성 시각 | 확정 |

Why:

- 사용자가 정한 대로 `manual_control_id`는 없다.
- `device_commands`는 실제 장치 명령과 ACK 상태만 담당한다.

## 확정 진행 기록

한 번에 16개 테이블을 모두 확정하지 않고 아래 순서로 사용자 확인을 받은 뒤 migration에 반영했다.

1. Global rules: timestamp default, enum 구현 방식, FK delete policy, numeric precision
2. Auth/business: `members`, `stores`, `memberships`, `store_invitations`, `refresh_tokens`
3. Device: `aircons`, `hubs`, `nodes`, `device_status_logs`
4. Time-series: `sensor_readings`, `weather_readings`, Timescale/partition primary key
5. Control/app actions: `control_policies`, `comfort_feedback`, `dashboard_ac_control_requests`, `control_decisions`, `device_commands`

현재 상태:

- 모든 실제 결정 항목은 `확정` 상태다.
- `migrations/versions/20260606_0001_mvp_schema.py`에 반영했다.
- 실제 DB 적용은 Docker/Postgres 실행 후 검증한다.

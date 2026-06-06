# Web/App Account Database Design

작성일: 2026-06-06
상태: draft, 사용자 합의 기반 1차 정리

## 결론

이 문서는 그린고래 MVP의 계정, 매장 기본정보, 매장 권한, 초대코드, refresh token 설계를 확정한다.

현재 설계는 `../mobile-app`과 `../web-dashboard` 문서가 요구하는 전체 DB를 모두 담지 않는다. 담는 범위는 다음 5개 테이블이다.

- `members`
- `stores`
- `memberships`
- `store_invitations`
- `refresh_tokens`

빠진 범위는 센서/허브/노드, 제어 명령, 자동제어 정책, 수동 오버라이드, 피드백, 이벤트, 절감 추정, 대시보드 명령 감사 로그다. 이 범위는 팀원이 만든 센서 DB와 병합할 때 별도 설계로 합쳐야 한다.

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
| `status` | Text | Yes | `active`, `suspended`, `withdrawn` |
| `terms_agreed_at` | Timestamptz | No | 서비스 약관 동의 시각 |
| `privacy_agreed_at` | Timestamptz | No | 개인정보 처리방침 동의 시각 |
| `marketing_opt_in` | Boolean | Yes | 마케팅 수신 동의 여부. Default `false` |
| `created_at` | Timestamptz | Yes | 생성 시각 |
| `updated_at` | Timestamptz | Yes | 수정 시각 |

Constraints:

- 로그인 식별자는 `oauth_provider + oauth_subject` 조합이다.
- `unique(oauth_provider, oauth_subject)`를 둔다.
- `email` unique 여부는 아직 확정하지 않는다. 이메일은 변경되거나 숨겨질 수 있고, Apple private relay처럼 실제 개인 이메일이 아닐 수 있다.
- `is_platform_admin = true`는 서비스 운영자 권한이다. 매장 owner/manager와 같은 뜻이 아니다.
- 매장 내 권한은 `memberships.store_role`로만 판단한다.
- `members.role`은 두지 않는다. 플랫폼 권한, 매장 권한, 결제 책임을 한 필드에 섞지 않기 위해서다.

### stores

운영 대상 매장이다. 센서/허브/제어 데이터가 나중에 붙을 기준 엔티티다.

| Column | Type | Required | Notes |
| --- | --- | --- | --- |
| `id` | UUID v7 | Yes | Primary key |
| `name` | Text | Yes | 매장명 |
| `address` | Text | Yes | 원문 주소 문자열 |
| `region` | Text | Yes | 필터/통계/날씨 연동용 지역. 예: `서울 강남구` |
| `store_type` | Text | Yes | 매장 종류. 예: `pc_room`, `cafe`, `restaurant` |
| `floor_area_m2` | Numeric | No | 매장 면적. DB는 m2 기준 저장, UI는 평 입력 가능 |
| `aircon_count` | Integer | Yes | 매장 에어컨 대수 |
| `business_hours` | JSONB | No | 요일별 영업시간과 특정일 휴무/예외 |
| `created_at` | Timestamptz | Yes | 생성 시각 |
| `updated_at` | Timestamptz | Yes | 수정 시각 |

Constraints:

- `aircon_count >= 0`
- `floor_area_m2 is null or floor_area_m2 > 0`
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
| `created_by_member_id` | UUID v7 | Yes | FK to `members.id`. 초대코드를 발급한 platform admin |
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
- `created_by_member_id`는 초대코드를 발급한 platform admin member를 의미한다.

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

## Authorization Model

권한 판단은 세 단계로 나눈다.

1. Platform admin: `members.is_platform_admin`
2. Store membership: `memberships.store_role`
3. Membership state: `memberships.status`

`is_platform_admin`은 서비스 운영자 권한이다. 특정 매장의 owner 권한과 동일하게 취급하지 않는다.

`store_role`은 매장 데이터 접근과 운영 기능 권한을 결정한다.

`status = archived`인 membership은 접근 권한을 주지 않는다.

## Coverage Review

### 현재 설계가 담는 것

`../mobile-app` 문서 기준으로 다음 요구는 현재 설계가 담는다.

- Google/Kakao/Naver/Apple 소셜 로그인 기반 내부 사용자 식별
- 소셜 로그인 후 active membership 여부 판단
- active membership이 없을 때 invite code로 membership 생성
- access token refresh를 위한 refresh token 저장/폐기
- 앱 secure storage에 저장할 `member_id`, `store_id`, `role`, token의 서버 근거
- 매장명, 주소, 지역, 매장 종류, 에어컨 수, 면적, 영업시간 기본값
- owner/staff/manager/viewer 권한의 DB 기준

`../web-dashboard` 문서 기준으로 다음 요구는 현재 설계가 일부 담는다.

- 플랫폼 관리자 여부를 `members.is_platform_admin`으로 표현
- 매장 목록/상세의 기준 엔티티인 `stores`
- 매장별 권한 판단의 기준인 `memberships`

### 부분 충돌 또는 문서 동기화 필요

다음은 sibling 문서와 현재 결정이 다르다.

| 항목 | sibling 문서 | 현재 결정 |
| --- | --- | --- |
| Social provider | mobile 문서 대부분은 Google/Kakao/Naver | 현재 DB는 Kakao/Naver/Google/Apple |
| Account table | mobile은 `user_accounts` + `social_identities` 분리 | MVP에서는 `members`에 `oauth_provider`, `oauth_subject`를 직접 둠 |
| Store role | mobile DB 문서는 `owner/manager/staff` | 현재 DB는 `owner/manager/staff/viewer` |
| Invite uses | mobile 문서는 `max_uses`, `used_count`, `status` | 현재 DB는 일회용 `used_at`, `revoked_at`, `expires_at` |
| Invite issuer | mobile 문서는 owner/manager staff invite 가능성을 언급 | 현재 정책은 platform admin만 초대 생성 |
| Dashboard auth | web dashboard 문서는 Supabase Auth + Google OAuth + email allowlist | 현재 DB는 `is_platform_admin` 기반 운영자 모델 |
| Store status | mobile/web 문서는 `stores.status`를 요구 | 현재 합의한 `stores`에는 아직 `status`가 없음 |
| PIN flow | approved mobile auth draft는 PIN setup/login을 보여줌 | 현재 DB에는 PIN credential/session 테이블이 없음 |

이 항목들은 DB 설계가 틀렸다는 뜻이 아니라, 기존 앱/대시보드 문서를 새 정책에 맞춰 수정하거나 후속 테이블을 추가해야 한다는 뜻이다.

### 현재 설계가 담지 않는 것

다음은 `../mobile-app`과 `../web-dashboard` 문서가 요구하지만 현재 5개 테이블에 없다.

| 요구 | 필요한 테이블 후보 | 이유 |
| --- | --- | --- |
| 허브/노드 등록과 상태 | `hubs`, `nodes` | dashboard store detail, device status, hardware id 표시 |
| 센서 로그 | `sensor_readings` | home current temperature/humidity, dashboard readings |
| 구역/AC 타일 | `store_zones`, `ac_profiles` | mobile approved drafts의 zone/AC tile, IR 제어 profile |
| 목표 온도 범위 | `control_policies` 또는 `store_energy_assumptions` | settings temperature range, automation policy |
| 수동 제어 명령 | `control_commands` | dashboard command issue/log/ACK |
| 수동 오버라이드 | `manual_overrides` | mobile manual override, active override 충돌 |
| 너무 더워요/추워요 | `comfort_feedback` | mobile feedback 저장과 운영 검토 |
| 최근 조치 | `control_events` 또는 user-facing event table | recent events, settings saved event, feedback event |
| 절감 추정 입력값 | `store_energy_assumptions` | rated power kW, AC count, target temp, business hours |
| 절감 추정 결과 | `savings_estimates` | estimated_kwh, confidence, method |
| 절감 근거 이벤트 | `savings_events` | energy_saving_mode, avoided_runtime_min |
| 실측 전력량 확장 | `energy_meters`, `energy_readings` | Runwise research의 파일럿/제품 단계 |
| 대시보드 명령 감사 | command audit fields or audit table | `created_by_email`, IP, user agent, request id |
| dashboard allowlist | env, Supabase, or `dashboard_allowed_members` | web-dashboard 보안 문서의 allowlist 요구 |
| PIN 로그인 | `member_pin_credentials` 후보 | approved auth draft가 PIN setup/login을 포함 |

## Follow-up Decisions

나중에 센서 DB와 합칠 때 결정해야 할 항목:

- `stores.status`를 지금 `stores`에 추가할지, 운영 상태를 별도 정책/센서 상태에서 계산할지
- mobile 문서의 `user_accounts`/`social_identities` 분리안을 유지할지, 현재 `members` 단일 테이블로 앱 문서를 갱신할지
- web dashboard의 Supabase Auth allowlist를 `members.is_platform_admin`과 어떻게 연결할지
- staff invite를 platform admin만 만들게 둘지, owner/manager가 만들 수 있게 확장할지
- `viewer` role을 모바일/대시보드 문서에도 반영할지
- PIN flow를 MVP에서 실제 구현할지, approved draft만 남기고 소셜 로그인+refresh token으로 시작할지
- business hours를 `stores.business_hours` JSONB로 유지할지, 정책/절감 계산 때문에 별도 테이블로 분리할지
- `aircon_count`를 `stores`와 `store_energy_assumptions` 중 어디에 최종 보관할지
- dashboard 수동 명령 감사 필드를 `control_commands`에 직접 둘지, 별도 audit table로 둘지

## Initial Migration Order

현재 문서 범위만 구현한다면 순서는 다음이 적절하다.

1. `members`
2. `stores`
3. `memberships`
4. `store_invitations`
5. `refresh_tokens`

센서/제어/절감 DB와 합치는 migration에서는 `stores`를 먼저 만들고, 그 뒤 `hubs`, `nodes`, `sensor_readings`, `ac_profiles`, `control_policies`, `control_commands`, `manual_overrides`, `comfort_feedback`, `control_events`, `savings_events`, `savings_estimates` 순서로 붙이는 것이 자연스럽다.

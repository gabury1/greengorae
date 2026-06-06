# Web App Database Design

## Scope

이 문서는 그린고래 웹앱의 멤버, 매장, 매장별 권한, 초대코드 DB 설계를 다룬다.

포함 범위:

- 멤버 계정
- 매장
- 매장 멤버십
- 매장 초대코드

제외 범위:

- 센서, 허브, 리포트, 제어 명령 DB
- 결제 이력, 청구서, 구독 플랜 DB
- 인증 세션, OAuth 계정 연결 DB

나중에 센서 DB와 합칠 때는 `stores`가 매장 운영 단위이자 센서/허브 데이터의 연결 기준이 된다.

## Naming

문서의 DB 컬럼명은 `snake_case`를 기준으로 한다.

앱/API 레이어에서 `createdAt`, `isPlatformAdmin`처럼 `camelCase`를 쓰더라도 DB에는 `created_at`, `is_platform_admin`처럼 저장한다.

## Tables

### members

웹앱을 사용하는 사람을 나타낸다. 한 멤버는 여러 매장에 속할 수 있다.

| Column | Type | Required | Notes |
| --- | --- | --- | --- |
| `id` | UUID | Yes | Primary key |
| `email` | Text | Yes | Login identity. Unique |
| `name` | Text | Yes | Display name |
| `is_platform_admin` | Boolean | Yes | Platform-wide admin flag. Default `false` |
| `created_at` | Timestamp | Yes | Created time |
| `updated_at` | Timestamp | Yes | Last updated time |

Constraints:

- `members.email`은 전체 시스템에서 unique다.
- `is_platform_admin = true`인 멤버는 매장 멤버십과 별개로 플랫폼 운영 권한을 가진다.
- 플랫폼 관리자는 매장 소유자를 의미하지 않는다. 매장별 권한은 반드시 `memberships`로 표현한다.

### stores

운영 대상 매장을 나타낸다.

| Column | Type | Required | Notes |
| --- | --- | --- | --- |
| `id` | UUID | Yes | Primary key |
| `name` | Text | Yes | Store name |
| `address` | Text | Yes | Store address |
| `created_at` | Timestamp | Yes | Created time |
| `updated_at` | Timestamp | Yes | Last updated time |

Constraints:

- `stores`는 웹앱 권한과 센서/허브 데이터가 만나는 기준 엔티티다.
- 같은 이름의 매장이 존재할 수 있으므로 `name` 단독 unique는 걸지 않는다.
- 주소 중복도 허용한다. 프랜차이즈, 테스트 매장, 주소 정제 문제를 고려한다.

### memberships

멤버가 특정 매장에 어떤 권한으로 속해 있는지를 나타낸다.

| Column | Type | Required | Notes |
| --- | --- | --- | --- |
| `id` | UUID | Yes | Primary key |
| `member_id` | UUID | Yes | FK to `members.id` |
| `store_id` | UUID | Yes | FK to `stores.id` |
| `store_role` | Text | Yes | `owner`, `manager`, `staff`, `viewer` |
| `is_billing_manager` | Boolean | Yes | Billing manager flag. Default `false` |
| `created_at` | Timestamp | Yes | Created time |
| `updated_at` | Timestamp | Yes | Last updated time |

Role meanings:

| Role | Meaning |
| --- | --- |
| `owner` | 매장의 최종 소유자. 매장당 1명만 존재 |
| `manager` | 매장 운영 관리자 |
| `staff` | 매장 실무 사용자 |
| `viewer` | 조회 전용 사용자 |

Constraints:

- 하나의 `member_id`는 같은 `store_id`에 멤버십을 1개만 가질 수 있다.
- 하나의 `store_id`에는 `store_role = 'owner'`인 멤버십이 1개만 존재할 수 있다.
- `store_role`은 정의된 role 값 중 하나여야 한다.
- `is_billing_manager`는 결제 담당 여부만 표현한다. 매장 소유권이나 플랫폼 관리자 권한을 대체하지 않는다.

Recommended indexes:

- Unique index on `(member_id, store_id)`
- Partial unique index on `(store_id)` where `store_role = 'owner'`
- Index on `store_id`
- Index on `member_id`

### store_invitations

매장에 새 멤버를 초대하기 위한 초대코드 상태를 저장한다.

| Column | Type | Required | Notes |
| --- | --- | --- | --- |
| `id` | UUID | Yes | Primary key |
| `store_id` | UUID | Yes | FK to `stores.id` |
| `code_hash` | Text | Yes | Hashed invitation code. Unique |
| `invite_role` | Text | Yes | Membership role granted by this invitation |
| `max_uses` | Integer | Yes | Maximum allowed uses. Must be greater than `0` |
| `used_count` | Integer | Yes | Current use count. Default `0` |
| `expires_at` | Timestamp | Yes | Expiration time |
| `revoked_at` | Timestamp | No | Revoked time. Null means not revoked |
| `created_by_member_id` | UUID | Yes | FK to `members.id` |
| `created_at` | Timestamp | Yes | Created time |
| `updated_at` | Timestamp | Yes | Last updated time |

Constraints:

- 초대코드 원본은 저장하지 않는다.
- `code_hash`만 저장한다.
- `code_hash`는 전체 시스템에서 unique다.
- `invite_role`은 `owner`, `manager`, `staff`, `viewer` 중 하나여야 한다.
- `max_uses`는 `1` 이상이어야 한다.
- `used_count`는 `0` 이상이어야 한다.
- `used_count`는 `max_uses`보다 커질 수 없다.

Recommended indexes:

- Unique index on `code_hash`
- Index on `store_id`
- Index on `created_by_member_id`
- Index on `expires_at`

## Invitation Rules

초대코드는 다음 조건을 모두 만족할 때만 사용할 수 있다.

- `revoked_at`이 null이다.
- 현재 시간이 `expires_at`보다 이르다.
- `used_count < max_uses`다.
- `invite_role`이 유효한 role 값이다.
- 초대코드를 사용하는 멤버가 해당 매장의 기존 멤버가 아니다.
- `invite_role = 'owner'`라면 해당 매장에 기존 owner 멤버십이 없어야 한다.

초대코드를 사용하면 다음 처리를 한 트랜잭션에서 수행한다.

1. `store_invitations` row를 조회하고 사용 가능 여부를 검증한다.
2. 같은 `store_id`, `member_id`의 기존 `memberships`가 없는지 확인한다.
3. `invite_role = 'owner'`라면 해당 매장의 기존 owner가 없는지 확인한다.
4. `memberships` row를 생성한다.
5. `store_invitations.used_count`를 1 증가시킨다.

트랜잭션으로 묶는 이유는 동시에 같은 초대코드를 사용하는 상황에서 `max_uses` 초과나 owner 중복 생성이 발생하지 않게 하기 위해서다.

## Store Creation Rule

매장을 생성할 때는 생성자를 해당 매장의 `owner` 멤버십으로 함께 생성하는 것을 기본 규칙으로 둔다.

기본 생성 흐름:

1. `stores` row를 생성한다.
2. 생성자 `member_id`로 `memberships` row를 생성한다.
3. 생성된 멤버십의 `store_role`은 `owner`로 설정한다.

이 흐름도 한 트랜잭션에서 수행한다.

## Authorization Model

권한 판단은 세 단계로 나눈다.

1. Platform admin: `members.is_platform_admin`
2. Store membership: `memberships.store_role`
3. Billing manager: `memberships.is_billing_manager`

`is_platform_admin`은 서비스 운영자 권한이다. 특정 매장의 owner 권한과 동일하게 취급하지 않는다.

`store_role`은 매장 데이터 접근과 운영 기능 권한을 결정한다.

`is_billing_manager`는 결제 관련 작업 권한을 별도로 부여하기 위한 플래그다. 예를 들어 owner가 아니더라도 결제 담당자로 지정할 수 있다.

## Open Decisions

이 문서는 현재 웹앱 권한/초대 DB 초안만 확정한다. 다음 항목은 센서 DB 또는 결제 설계와 병합할 때 다시 결정한다.

- 센서/허브 테이블이 `stores.id`를 직접 참조할지 여부
- 매장 삭제를 soft delete로 처리할지 여부
- owner 변경 또는 owner 이전 플로우
- 결제 담당자가 필요한 정확한 권한 범위
- 초대코드 해시 알고리즘과 salt/pepper 관리 방식

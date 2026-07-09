# TG-194 Dashboard Users CRUD Implementation Plan

작성일: 2026-07-09  
상태: 구현 전 계획 문서  
범위: `be` + `web-dashboard` 우선, `mobile-app`은 회원/멤버십 변경에 따른 세션 회귀 검증만 포함  
비범위: firmware, tempio runtime, hardware connection, 실기기 MQTT 검증

## 1. 결론

TG-194는 단순한 "users 테이블 CRUD 화면"이 아니다. 현재 repo 기준으로 안전하게 구현하려면 `members`와 `memberships`에 대한 운영자용 API, dashboard BFF route, dashboard `/users` 실데이터 UI를 새로 만들어야 한다. 특히 `memberships`는 row CRUD가 아니라 상태 전이로 다뤄야 한다.

P0에서 구현할 기능은 아래로 한정한다.

1. Dashboard 회원 목록/검색/상세 조회
2. Dashboard-managed pending member 생성
3. 회원 프로필/상태/platform admin flag 수정
4. 회원 suspend soft delete
5. 매장 멤버십 조회
6. 멤버십 추가 또는 archived membership 재활성화
7. 멤버십 role/status 변경
8. 멤버십 archive soft delete
9. owner add endpoint
10. dashboard `/users` 목업 제거 및 Cloudflare Access 기반 dashboard shell 안에서 실데이터 연결

Bearer token은 이번 P0에서 dashboard admin에게 발급하는 기능이 아니다. Bearer 이야기가 나온 이유는 BE dashboard endpoint가 현재 `HTTPBearer` dependency를 가지고 있고, web-dashboard의 서버사이드 API client는 Bearer를 보내지 않기 때문이다. 현재 dashboard 로그인은 Cloudflare Access가 담당하므로, P0에서는 별도 로그인, dashboard token 발급, Cloudflare Access JWT의 BE 직접 검증, BFF-only service secret 대체를 만들지 않는다. 대신 로컬/스테이징 통합 조건으로 기존 BE dashboard auth가 통과하는 상태, 즉 `TEMPIO_ENABLE_DEV_DASHBOARD_AUTH=true`와 seed된 platform admin을 명시한다.

## 2. 현재 확인된 사실

### Linear / product source

- TG-194 제목은 `[대시보드] 유저(회원/멤버십) 관리 CRUD - BE+대시보드 신규`로 확인된 상태다.
- 관련 작업 범위는 BE API, DB row 처리, dashboard BFF, `/users` UI 연결이다.
- dashboard는 현재 Cloudflare Access로 보호하고 있고, 자체 login/Supabase login은 나중에 한다.
- firmware, hardware connection, tempio runtime smoke는 이번 계획에서 제외한다.

### Backend facts

- Dashboard API prefix는 `/api/v1/dashboard`다.
  - `be/app/core/adapters/inbound/api_v1_router.py`
  - `be/app/core/adapters/inbound/dashboard_router.py:122`
- 현재 dashboard router에는 stores, commands, invitations, work-orders, control endpoint가 있으나 users/memberships CRUD가 없다.
  - `be/app/core/adapters/inbound/dashboard_router.py:125`
  - `be/app/core/adapters/inbound/dashboard_router.py:404`
- BE dashboard auth dependency는 `HTTPBearer(auto_error=False)`를 사용한다.
  - `be/app/common/dependencies.py:184-198`
- dev dashboard auth가 켜져 있으면 Bearer 없이 seed된 active platform admin으로 통과한다.
  - `be/app/core/application/dashboard/verify_dashboard_admin_usecase.py:18-27`
- dev dashboard auth 기본값은 off다.
  - `be/app/common/config.py:15`
- `members`는 `email`, `name`, `phone`, `oauth_provider`, `oauth_subject`, `is_platform_admin`, `status`, `withdrawn_at`를 가진다.
  - `be/migrations/versions/20260606_0001_mvp_schema.py:38-61`
- `memberships`는 `member_id`, `store_id`, `store_role`, `status`를 가진다.
  - `be/migrations/versions/20260606_0001_mvp_schema.py:150-165`
- `memberships`에는 다음 제약이 있다.
  - `(member_id, store_id)` unique: `be/migrations/versions/20260606_0001_mvp_schema.py:162`
  - active owner는 store당 여러 명 가능: 초기 unique index는 `be/migrations/versions/20260709_0001_allow_multiple_store_owners.py`에서 제거
  - active member는 한 store만: `be/migrations/versions/20260606_0001_mvp_schema.py:173-179`
- `DashboardErrorCode`에는 user/membership 전용 error code가 아직 없다.
  - `be/app/common/error/errorcode/dashboard_error_code.py:6-37`

### Dashboard facts

- 현재 `/users`는 dashboard shell 밖의 `app/users/page.tsx`에 있고, `Topbar`와 목업 preview만 렌더링한다.
  - `web-dashboard/app/users/page.tsx:1-17`
- `UserManagementPreview`는 하드코딩된 2개 user row와 disabled button만 가진다.
  - `web-dashboard/src/components/dashboard-preview-screens.tsx:3-16`
  - `web-dashboard/src/components/dashboard-preview-screens.tsx:35-57`
  - `web-dashboard/src/components/dashboard-preview-screens.tsx:89-90`
- dashboard BFF route는 stores/work-orders/control/device 계열만 있고 users route가 없다.
  - `web-dashboard/app/api/dashboard/stores/route.ts`
  - `web-dashboard/app/api/dashboard/work-orders/route.ts`
- Next BFF auth wrapper는 `requireDashboardApiAuth()`다.
  - `web-dashboard/src/lib/api-auth.ts:4-27`
- web-dashboard는 Cloudflare Access email/JWT/cookie에서 email을 읽는다.
  - `web-dashboard/src/lib/auth.ts:45-55`
- Cloudflare Access email이 있으면 allowlist 없이 authenticated로 처리한다.
  - `web-dashboard/src/lib/auth.ts:75-83`
- 현재 `tempioFetch`는 Bearer 미전송을 명시한다.
  - `web-dashboard/src/lib/api/client.ts:1-10`
  - `web-dashboard/src/lib/api/client.ts:38-43`
- sidebar에는 user management 메뉴가 없다.
  - `web-dashboard/src/components/sidebar.tsx:42-58`

### Mobile facts

- mobile app의 직접 호출 범위는 `/api/v1/auth/*`, `/api/v1/mobile/*`다.
  - `mobile-app/docs/api-contract.md`
- access token claim은 `store_id`, `store_role`을 포함한다.
  - `be/app/core/application/auth/current_session.py:103-108`
- current session은 DB의 active membership과 token claim의 store/role 일치를 매 요청 확인한다.
  - `be/app/core/application/auth/get_current_session_usecase.py:20-31`
  - `be/app/core/application/auth/current_session.py:43-61`
- mobile auth bootstrap은 `/me` 실패 후 refresh를 시도하고, refresh 실패 시 local session을 clear한다.
  - `mobile-app/lib/features/auth/providers/auth_controller.dart:126-166`

## 3. 깨진/불완전한 연결 지점

1. **Cloudflare Access와 BE dashboard auth가 연결되어 있지 않다.**  
   Cloudflare Access는 web-dashboard edge/BFF의 인증이다. BE dashboard endpoint는 여전히 `get_dashboard_admin_session`을 요구한다. web-dashboard `tempioFetch`는 Bearer를 보내지 않는다. 따라서 BE dev dashboard auth가 꺼진 환경에서는 `/api/v1/dashboard/*` 호출이 막힌다.

2. **dashboard `/users`는 현재 목업이다.**  
   route, BFF API, API client, type, mapper, UI component, tests가 모두 없다.

3. **멤버십은 insert/update/delete로 끝나지 않는다.**  
   `(member_id, store_id)` unique 때문에 archived membership을 다시 추가할 때 새 row insert를 하면 실패한다. 기존 row를 reactivate해야 한다.

4. **owner 추가/제거는 마지막 active owner를 남겨야 한다.**  
   active owner는 매장당 여러 명 가능하다. owner 추가는 기존 owner를 demote하지 않고, owner 제거/강등/suspend만 마지막 active owner를 없애지 않도록 막는다.

5. **hard delete는 현재 schema 정책과 맞지 않는다.**  
   `members`는 여러 테이블에서 참조된다. `DELETE /users/{id}`는 물리 삭제가 아니라 `status='suspended'`, `withdrawn_at=now()`로 정의해야 한다.

6. **self-lockout 위험이 있다.**  
   dashboard admin도 `members.is_platform_admin=true`로 표현된다. 운영자가 자기 자신을 suspend하거나 platform admin에서 내리면 dashboard 접근이 끊길 수 있다.

7. **mobile session 영향이 크다.**  
   role 변경은 기존 access token의 `store_role`과 DB membership role을 불일치시킨다. archive는 active membership을 없애므로 mobile은 다음 `/me` 또는 refresh에서 unauthenticated 흐름으로 갈 수 있다.

8. **Recent Events는 TG-194 users CRUD와 직접 연결되어 있지 않지만 release guard로 분리해야 한다.**  
   원래 통합 릴리스 조건에 "BE가 node에 보낸 제어/통신 로그가 mobile Recent Events에 보이는지"가 있었으나, 이번 구현 우선순위는 dashboard-BE users CRUD다. 하드웨어/tempio runtime은 제외하되, release check에는 mobile recent-events visibility gap을 별도 P1/P2로 남긴다.

## 4. 파트별 구현 계획 표

| 파트 | 해야 할 일 | 수정 파일 | 새 파일 | 이유 | 완료 조건 | 테스트 |
| --- | --- | --- | --- | --- | --- | --- |
| BE auth/config | TG-194 local/staging 통합 전제 문서화. P0에서는 Bearer 발급 없음. `TEMPIO_ENABLE_DEV_DASHBOARD_AUTH=true` + seeded platform admin을 integration precondition으로 둔다. | `be/docs/api/dashboard-api-implementation-plan.md` 또는 이 plan의 release check | 없음 | Cloudflare Access는 dashboard BFF 인증이고 BE auth는 별도라서, 환경 전제가 없으면 dashboard가 401/500으로 막힌다. | 로컬 smoke 전에 BE dashboard stores/users가 Bearer 없이 통과하는 조건이 명확하다. | `uv run pytest tests/unit/test_dashboard_auth.py -q` |
| BE error contract | user/membership 전용 `DashboardErrorCode` 추가 | `be/app/common/error/errorcode/dashboard_error_code.py` | 없음 | owner add, last owner, duplicate email, self-lockout 같은 business error를 envelope으로 안정적으로 반환해야 한다. | 400/403/404/409/422가 명확히 분리된다. | unit usecase error tests |
| BE DTO | users/memberships request/response DTO 추가 | `be/app/core/adapters/inbound/dto/dashboard_request.py`, `be/app/core/adapters/inbound/dto/dashboard_response.py` | 없음 | dashboard API 성공 envelope 안의 data shape를 고정해야 FE mapper가 안정된다. | list/detail/mutation response schema가 고정된다. | router unit tests |
| BE ports | dashboard user repository port 정의 | 없음 | `be/app/core/ports/dashboard_user_repository.py` | 기존 `DashboardAdminRepository`는 auth용이라 CRUD 책임과 분리해야 한다. | usecase가 DB adapter에 직접 의존하지 않는다. | usecase unit tests with fake repo |
| BE repository | Postgres implementation. list/search, create pending member, update member, suspend member, list memberships, create/reactivate membership, update/archive membership, add owner transaction. | 없음 | `be/app/core/adapters/outbound/postgres_dashboard_user_repository.py` | DB constraint를 transaction 안에서 처리해야 한다. | archived reactivation, owner add, self-lockout 관련 DB behavior가 구현된다. | `tests/integration/test_dashboard_user_api_db.py`, repository integration tests |
| BE usecases | 각 endpoint별 application usecase 추가 | `be/app/common/container.py` | `be/app/core/application/dashboard/list_dashboard_users_usecase.py`, `get_dashboard_user_detail_usecase.py`, `create_dashboard_user_usecase.py`, `update_dashboard_user_usecase.py`, `suspend_dashboard_user_usecase.py`, `list_store_memberships_usecase.py`, `create_store_membership_usecase.py`, `update_store_membership_usecase.py`, `archive_store_membership_usecase.py`, `transfer_store_owner_usecase.py` | business rule을 router/repository에 흩뿌리지 않기 위해 usecase에 둔다. | 모든 mutation이 self-lockout, last owner, active-one-store, archived reactivation 규칙을 통과한다. | `tests/unit/test_dashboard_user_usecases.py` |
| BE router | dashboard users/memberships endpoints 추가 | `be/app/core/adapters/inbound/dashboard_router.py`, `be/app/common/dependencies.py` | 없음 | `/api/v1/dashboard/users` 표면을 만든다. | OpenAPI에 TG-194 endpoints가 보이고 success/error envelope이 맞다. | `tests/unit/test_dashboard_user_router.py` |
| BE DB/migration | P0는 schema 변경 없이 기존 `members`, `memberships` 사용. 검색 성능이 문제일 때만 P1 index migration 검토. | 없음 | P1: `be/migrations/versions/<revision>_tg194_dashboard_user_indexes.py` | 현재 schema가 필요한 필드를 이미 가진다. 무리한 migration은 릴리스 리스크를 키운다. | P0 구현에 새 column이 필요하지 않다. | migration 없으면 DB smoke 생략. index 추가 시 migration import smoke |
| Dashboard BFF | Next API routes 추가. `requireDashboardApiAuth()`를 모든 route에 적용. | 없음 | `web-dashboard/app/api/dashboard/users/route.ts`, `web-dashboard/app/api/dashboard/users/[memberId]/route.ts`, `web-dashboard/app/api/dashboard/users/[memberId]/memberships/route.ts`, `web-dashboard/app/api/dashboard/users/[memberId]/memberships/[membershipId]/route.ts`, `web-dashboard/app/api/dashboard/stores/[storeId]/owner/route.ts` | browser에서 BE를 직접 치지 않고 BFF auth/rate/error mapping을 통과하게 한다. | `/api/dashboard/users`가 BE users API를 proxy하고 status code를 보존한다. | route tests or API client tests |
| Dashboard API client/types | FE type, BE mapper, dashboard API functions 추가 | `web-dashboard/src/lib/types.ts`, `web-dashboard/src/lib/api/mappers.ts`, `web-dashboard/src/lib/api/index.ts`, `web-dashboard/src/lib/dashboard-api.ts` | `web-dashboard/src/lib/api/__fixtures__/dashboard-users-list.json` | UI가 BE response shape 변화에 직접 묶이지 않도록 mapper를 둔다. | `DashboardUser`, `DashboardMembership` 타입으로 UI가 렌더링된다. | `npm run test -- src/lib/api/mappers.test.ts src/lib/dashboard-api.test.ts` |
| Dashboard UI | 목업 제거. `/users`를 dashboard shell로 이동하고 실데이터 table/form/modal 구현. Sidebar 메뉴 추가. | `web-dashboard/src/components/sidebar.tsx`, `web-dashboard/src/components/dashboard-preview-screens.tsx`, `web-dashboard/app/users/page.tsx` | `web-dashboard/app/(dashboard)/users/page.tsx`, `web-dashboard/src/components/users/user-management.tsx`, `web-dashboard/src/components/users/user-table.tsx`, `web-dashboard/src/components/users/user-form.tsx`, `web-dashboard/src/components/users/membership-panel.tsx` | 현재 `/users`는 실제 dashboard layout 밖이고 목업이다. | `/users`에서 검색, 상세, suspend, membership archive/reactivate, owner add가 실제 API로 동작한다. | component tests, Playwright/browser smoke |
| Dashboard Cloudflare safety | P0 필수 기능은 아님. Access header 없는 production fallback은 별도 보안 hardening으로 제거 또는 local-only 처리 | `web-dashboard/src/lib/auth.ts`, `web-dashboard/src/lib/auth.test.ts` | 없음 | Cloudflare Access가 빠진 도메인이 열리면 fallback email로 authenticated가 될 위험이 있다. 다만 TG-194 CRUD 본체와는 분리한다. | P1 선택 작업으로 처리하거나, 보안 hardening을 같은 PR에 넣기로 명시 결정한다. | `npm run test -- src/lib/auth.test.ts` |
| Mobile regression | UI 구현 없음. member status/membership role/archive가 mobile auth에 미치는 영향 테스트/문서화 | `mobile-app/docs/api-contract.md` 또는 release notes, 필요 시 auth tests | 필요 시 `mobile-app/test/features/auth/...` | TG-194 mutation은 mobile token/session에 직접 영향을 준다. | role 변경 후 old token invalid, archive 후 session clear 흐름이 기대값으로 검증된다. | `flutter analyze`, `flutter test` |
| Docs/release | 계획/계약/릴리스 체크 업데이트 | `be/docs/api/dashboard-api-implementation-plan.md`, `web-dashboard/docs/plans/usecase-verification-scenarios.md`, 이 문서 | 없음 | 구현자가 Bearer/Login/Cloudflare/DB 제약을 혼동하지 않게 한다. | P0/P1/P2와 smoke 명령이 문서화된다. | docs grep/check |

## 5. E2E 데이터 흐름

### 5.1 Dashboard user list

1. Admin opens `https://dashboard.../users`.
2. Cloudflare Access authenticates the browser before Next.js.
3. `web-dashboard/src/lib/auth.ts` reads `cf-access-authenticated-user-email` or Access JWT/cookie.
4. `app/(dashboard)/users/page.tsx` renders dashboard shell and calls dashboard users client.
5. Browser calls Next BFF `GET /api/dashboard/users?q=&status=&storeId=`.
6. BFF runs `requireDashboardApiAuth()`.
7. BFF calls BE `GET /api/v1/dashboard/users`.
8. BE route uses `get_dashboard_admin_session`.
9. In P0 local/staging integration, BE passes through dev dashboard auth with seeded platform admin.
10. Usecase calls dashboard user repository.
11. Repository joins `members`, `memberships`, `stores` and returns normalized user rows.
12. BE returns success envelope.
13. BFF maps envelope to dashboard API response.
14. UI renders table and disabled/available actions based on status/role.

### 5.2 Dashboard user create

1. Admin submits user creation form.
2. UI calls `POST /api/dashboard/users`.
3. BFF validates dashboard auth and forwards payload.
4. BE validates normalized email, display name, platform admin flag, and optional initial membership.
5. Repository checks duplicate active email/pending oauth subject policy.
6. P0 creates a dashboard-managed pending member using existing schema:
   - `oauth_provider='google'`
   - `oauth_subject='pending:<normalized_email>'`
   - `status='active'`
   - `is_platform_admin` as requested, subject to self-lockout/admin policy
7. If initial membership is requested, repository creates or reactivates membership in the same transaction.
8. Response returns created user detail with memberships.

Important limitation: this pending member does not automatically merge with a future mobile social login. If the intended user is a normal app/store user, product should prefer existing store invitation flow or a later P1 account-claiming flow.

### 5.3 Membership add/reactivate

1. Admin selects an existing member or newly created pending member.
2. UI calls `POST /api/dashboard/users/{memberId}/memberships`.
3. BE checks target member is active and not withdrawn.
4. BE checks target store is active/onboarding and not archived.
5. If `(member_id, store_id)` exists with `status='archived'`, reactivate and update role instead of insert.
6. If member already has active membership in another store, return 409 because current schema allows one active store per member.
7. If role is `owner`, add/reactivate the membership as another owner without demoting existing owners.
8. Return updated user detail or membership detail.

### 5.4 Membership archive

1. Admin clicks remove/archive membership.
2. UI calls `DELETE /api/dashboard/users/{memberId}/memberships/{membershipId}`.
3. BE loads membership and store.
4. If membership is active owner and it is the last active owner, return `DASHBOARD_LAST_OWNER_FORBIDDEN`.
5. Otherwise set `status='archived'`.
6. Existing mobile session for that user will fail on next `/me` or refresh because active membership no longer matches.

### 5.5 Owner add

1. Admin selects a member to add as owner.
2. UI calls `PUT /api/dashboard/stores/{storeId}/owner` with `member_id`.
3. BE opens a transaction.
4. BE locks target membership rows.
5. If target member has archived membership in this store, reactivate it.
6. If target member has active membership in another store, return 409.
7. Set target membership to `store_role='owner'`, `status='active'`.
8. Keep existing owners unchanged.
9. Commit atomically.
10. Return store owner summary.

### 5.6 Mobile session impact

1. Admin changes a user's membership role from `staff` to `manager`.
2. Existing mobile access token still contains old `store_role`.
3. Next mobile API call checks token claim against DB membership role.
4. BE returns auth error because role/store no longer match.
5. Mobile attempts refresh during bootstrap or API handling.
6. New token reflects current active membership if refresh is still valid and membership remains active.
7. If membership was archived or member suspended, refresh/current session cannot build active context and mobile clears local session.

This is expected behavior, but tests and release notes must make it explicit.

## 6. TG-194 구현 순서

### Phase 0 - Contract and auth preflight

1. Confirm runtime target for first integration:
   - local BE + local web-dashboard
   - or staging BE behind restricted network
2. Set local/staging precondition:
   - `TEMPIO_ENABLE_DEV_DASHBOARD_AUTH=true`
   - seed at least one `members.is_platform_admin=true`, `status='active'`, `withdrawn_at is null`
3. Confirm no P0 dashboard admin token issuance.
4. Confirm Cloudflare Access is the dashboard login boundary.
5. Do not implement new dashboard auth in TG-194. `web-dashboard/src/lib/auth.ts` production fallback cleanup is optional security hardening, not a P0 CRUD requirement.

### Phase 1 - BE RED tests

Create failing tests before implementation.

1. `be/tests/unit/test_dashboard_user_usecases.py`
   - list users returns memberships summary
   - create pending member normalizes email
   - duplicate email/pending subject returns conflict
   - suspend member blocks self-lockout
   - suspend member blocks last owner without transfer
   - membership add reactivates archived row
   - membership add rejects active membership in another store
   - membership archive rejects last owner
   - owner add keeps existing owners unchanged
2. `be/tests/unit/test_dashboard_user_router.py`
   - endpoint path/method/payload success
   - error envelope mapping
   - dashboard admin dependency required
3. `be/tests/integration/test_dashboard_user_api_db.py`
   - DB unique constraints are handled by usecase, not leaked as 500
   - archived reactivation uses same row
   - owner endpoint can add another active owner
   - member suspend soft deletes without physical delete

### Phase 2 - BE implementation

1. Add error codes:
   - `DASHBOARD_USER_NOT_FOUND`
   - `DASHBOARD_USER_EMAIL_TAKEN`
   - `DASHBOARD_INVALID_USER_PAYLOAD`
   - `DASHBOARD_MEMBERSHIP_NOT_FOUND`
   - `DASHBOARD_MEMBERSHIP_CONFLICT`
   - `DASHBOARD_MEMBER_ALREADY_ACTIVE_IN_STORE`
   - `DASHBOARD_LAST_OWNER_FORBIDDEN`
   - `DASHBOARD_OWNER_TRANSFER_CONFLICT`
   - `DASHBOARD_SELF_LOCKOUT_FORBIDDEN`
   - `DASHBOARD_HARD_DELETE_FORBIDDEN`
2. Add DTOs.
3. Add `DashboardUserRepository` port.
4. Add Postgres adapter with explicit transactions for mutations.
5. Add usecases.
6. Wire container/dependencies.
7. Add routes to `dashboard_router.py`.
8. Run targeted BE tests.

### Phase 3 - Dashboard RED tests

1. Update `src/lib/auth.test.ts` with Cloudflare Access email and missing-header behavior.
2. Add mapper fixture/test for dashboard users.
3. Add dashboard API boundary tests.
4. Replace preview component tests with real users UI tests.

### Phase 4 - Dashboard implementation

1. Add types:
   - `DashboardUser`
   - `DashboardMembership`
   - `DashboardUserStatus`
   - `DashboardMembershipRole`
   - `DashboardMembershipStatus`
2. Add BE response mappers.
3. Add `dashboardApi.users` helpers.
4. Add BFF routes.
5. Move route from `app/users/page.tsx` to `app/(dashboard)/users/page.tsx`.
6. Add sidebar item with `User` icon.
7. Implement table/search/detail/membership panel.
8. Implement create/suspend/archive/reactivate/owner add controls.
9. Remove or de-scope `UserManagementPreview` so it no longer represents the real `/users` route.

### Phase 5 - Mobile regression and docs

1. Add or update mobile auth tests if existing harness supports it.
2. Document expected behavior:
   - role change may invalidate current access token
   - archived membership logs the user out or sends them to join-store flow
   - suspended member cannot authenticate
3. Do not add dashboard APIs to mobile.

### Phase 6 - Integration smoke

1. Run BE locally with dev dashboard auth on.
2. Run web-dashboard with mock off and `TEMPIO_API_BASE_URL` pointing to BE.
3. Open `/users` behind local auth bypass or Cloudflare Access-equivalent header injection.
4. Verify:
   - list loads
   - create pending member works
   - add membership works
   - archive membership works
   - owner add keeps existing owners
   - self suspend/platform-admin demotion is blocked
   - no hard delete is issued

## 7. Recent Events 선행 보완 순서

이번 TG-194 dashboard users CRUD의 P0에는 Recent Events 구현을 넣지 않는다. 다만 기존 통합 릴리스 조건에서 "BE가 node에 보낸 제어/통신 로그가 mobile Recent Events에 보이는지"가 선행 조건이면 아래를 별도 guard로 둔다.

### 확인해야 하는 파일

BE:

- `be/app/core/adapters/inbound/mobile_router.py`
- `be/app/core/application/mobile/*recent*`
- `be/app/core/adapters/outbound/postgres_repo.py`
- `be/app/core/application/control/*`
- `be/app/core/adapters/inbound/dashboard_router.py`
- `be/migrations/versions/20260606_0001_mvp_schema.py`

Mobile:

- `mobile-app/lib/features/home/data/*recent*`
- `mobile-app/lib/features/home/models/*recent*`
- `mobile-app/lib/features/home/screens/*`
- `mobile-app/lib/core/api/*`

### 이대로 구현해도 mobile에서 로그가 안 보일 수 있는 경우

1. 자동제어가 `device_commands`에 row를 쓰지 않고 runtime log만 남기는 경우
2. dashboard 수동 제어는 `device_commands`를 쓰지만 mobile recent-events query가 해당 command type을 필터링하지 않는 경우
3. MQTT ACK가 command row status를 갱신하지만 mobile model이 ACK status를 event로 변환하지 않는 경우
4. `/api/v1/mobile/recent-events`가 store/member context 기준으로 command row를 join하지 않는 경우
5. dashboard admin이 생성한 command라 `member_id`가 null이거나 platform admin member라서 mobile query에서 제외되는 경우
6. event timestamp가 `created_at`/`acked_at` 중 하나로 통일되지 않아 최신순에서 밀리는 경우
7. mobile repository/model/screen이 API response field 이름을 다르게 기대하는 경우

### 보완 순서

1. BE 자동제어 발행 경로가 `device_commands`를 쓰는지 확인
2. dashboard 수동 제어 발행 경로가 `device_commands`를 쓰는지 확인
3. MQTT ACK가 command row에 반영되는지 확인
4. `/api/v1/mobile/recent-events`가 command issued/acked event를 반환하는지 확인
5. mobile Recent Events repository/model/screen이 해당 event를 렌더하는지 확인
6. 통합 테스트를 추가한 뒤 TG-194 users CRUD release와 분리된 P1/P2로 처리

## 8. 테스트 명령 목록

### BE

```bash
cd /Users/junhyeong/Documents/greengorae/be
uv run pytest tests/unit/test_dashboard_auth.py -q
uv run pytest tests/unit/test_dashboard_user_usecases.py -q
uv run pytest tests/unit/test_dashboard_user_router.py -q
uv run pytest tests/integration/test_dashboard_user_api_db.py -q
uv run pytest tests/unit -q
uv run pytest tests/integration -q
```

Migration이 없으면 `alembic upgrade`는 실행하지 않는다. P1 index migration을 추가할 때만 아래 smoke를 별도 수행한다.

```bash
cd /Users/junhyeong/Documents/greengorae/be
uv run alembic history | head -5
uv run python -m py_compile migrations/versions/<revision>_tg194_dashboard_user_indexes.py
```

### Dashboard

```bash
cd /Users/junhyeong/Documents/greengorae/web-dashboard
npm run typecheck
npm run test -- src/lib/auth.test.ts
npm run test -- src/lib/api/mappers.test.ts src/lib/dashboard-api.test.ts
npm run test
npm run lint
npm run build
```

### Mobile

```bash
cd /Users/junhyeong/Documents/greengorae/mobile-app
flutter analyze
flutter test
```

### Manual smoke

```bash
cd /Users/junhyeong/Documents/greengorae/be
TEMPIO_ENABLE_DEV_DASHBOARD_AUTH=true uv run uvicorn app.main:app --reload --port 8000
```

```bash
cd /Users/junhyeong/Documents/greengorae/web-dashboard
TEMPIO_API_BASE_URL=http://localhost:8000/api/v1 npm run dev
```

Smoke checklist:

- `GET /api/v1/dashboard/users` returns success envelope.
- `/users` loads through dashboard shell.
- 검색어 없는 list, email search, store filter가 동작한다.
- pending user create 후 list에 보인다.
- membership add/reactivate가 동작한다.
- last owner archive가 422/409 계열 business error로 막힌다.
- owner add 후 active owner가 늘고 기존 owner가 유지된다.
- self platform-admin demotion/suspend가 막힌다.
- mobile login session regression test가 기대값을 따른다.

## 9. 리스크

1. **BE auth mismatch**  
   Cloudflare Access만 켠다고 BE dashboard auth가 통과하지 않는다. 이번 범위에서는 Cloudflare Access JWT 검증이나 BFF-only service secret을 새로 만들지 않는다. P0에서는 기존 BE dashboard auth가 통과하는 런타임 조건을 integration precondition으로 둔다.

2. **production fallback auth risk**  
   `web-dashboard/src/lib/auth.ts:81-83`은 Access header가 없어도 production에서 fallback email로 authenticated 처리할 수 있다. Cloudflare Access가 빠진 도메인이 열리면 위험하다.

3. **pending member와 실제 mobile OAuth 계정 병합 문제**  
   P0의 dashboard-managed pending member는 미래 social login과 자동 병합되지 않는다. 앱 사용자 onboarding에는 기존 invitation flow가 더 안전하다.

4. **owner removal semantics**  
   owner 추가는 additive다. 제거/강등/suspend는 마지막 active owner를 남기는지 검증해야 한다.

5. **single active store constraint**  
   현재 schema는 한 member가 여러 store에 active membership을 갖는 것을 막는다. 다점포 운영자를 원하면 TG-194 범위를 넘는 auth/schema 변경이다.

6. **mobile UX surprise**  
   admin role change/archive가 mobile 사용자에게 갑자기 로그아웃처럼 보일 수 있다. release note와 regression test가 필요하다.

7. **DB baseline drift**  
   로컬 DB migration 상태가 repo head와 다를 수 있다. TG-194 integration 전에 DB baseline을 맞춰야 한다.

8. **Recent Events release guard**  
   users CRUD를 완성해도 mobile Recent Events의 control log visibility는 별도 경로다. 같은 release gate로 묶으면 TG-194가 예상보다 커진다.

## 10. 확인 필요

1. P0에서 dashboard-created member를 허용할지, 아니면 "기존 회원 검색 + invitation flow"로 제한할지 결정이 필요하다. 이 계획은 pending member 생성을 허용하되, mobile OAuth 자동 병합은 P0 제외로 둔다.
2. owner 제거/강등 UI에서 마지막 active owner 방지 에러를 어떻게 노출할지 확인해야 한다.
3. platform admin flag를 dashboard `/users`에서 수정 가능하게 할지, 별도 admin-only control로 숨길지 확인해야 한다.
4. production fallback email auth를 TG-194 PR에서 같이 제거할지 확인해야 한다. 추천은 P0 포함이다.
5. Recent Events visibility를 TG-194 release blocker로 유지할지, TG-143 계열 별도 blocker로 분리할지 확인해야 한다.

## 11. 자기 반박

### 반박 1: "CRUD니까 그냥 members/memberships insert/update/delete 만들면 되는 것 아닌가?"

아니다. `memberships`는 `(member_id, store_id)` unique와 active owner/member partial unique를 가진다. archived membership이 있는 경우 insert가 아니라 reactivate를 해야 한다. owner 변경은 반드시 transaction이어야 한다.

반영: P0에 `create_or_reactivate_membership`과 `transfer_store_owner_usecase`를 넣었다.

### 반박 2: "Cloudflare Access가 로그인인데 왜 BE auth를 신경 쓰나?"

Cloudflare Access는 dashboard app 앞단을 보호하지만 BE는 여전히 `get_dashboard_admin_session`을 실행한다. web-dashboard `tempioFetch`는 Bearer를 보내지 않는다. BE dev dashboard auth가 꺼져 있으면 API가 막힌다.

반영: P0는 Bearer 발급이 아니라 dev dashboard auth integration precondition을 명시한다. Cloudflare Access JWT BE 검증 또는 BFF-only service secret은 이번 계획에서 제외한다.

### 반박 3: "DELETE endpoint가 있으면 hard delete 해야 하는 것 아닌가?"

아니다. `members`는 refresh tokens, memberships, feedback, control request, device command 등에서 참조된다. hard delete는 FK와 감사 추적을 깨뜨린다.

반영: `DELETE /users/{id}`는 suspend soft delete, `DELETE /memberships/{id}`는 archive로 정의한다.

### 반박 4: "dashboard admin도 user니까 자유롭게 수정 가능해야 하는 것 아닌가?"

위험하다. platform admin도 같은 `members` table이다. 자기 자신을 suspend하거나 platform admin에서 내리면 dashboard 접근이 끊길 수 있다.

반영: self-lockout 방지 error와 tests를 P0에 넣었다.

### 반박 5: "mobile은 이번 범위가 아닌데 왜 테스트하나?"

회원 status와 membership role/archive는 mobile auth 세션의 핵심 입력이다. UI를 만들지 않더라도 BE mutation이 mobile session을 깨뜨리는 방식은 검증해야 한다.

반영: mobile UI 변경은 제외하되 auth/session regression을 P0 release check에 넣었다.

### 반박 6: "Recent Events는 왜 여기 남겨두나?"

원래 통합 릴리스 조건에 포함되어 있었기 때문이다. 다만 현재 사용자가 hardware/tempio 쪽을 제외하고 dashboard-BE 먼저 하자고 좁혔으므로 P0 구현 범위에서는 제외한다.

반영: Recent Events는 separate release guard로 남기고, TG-194 users CRUD P0와 분리했다.

## 12. 최종 P0/P1/P2 계획

### P0 - TG-194 dashboard users CRUD가 실제로 동작하는 최소 안전 범위

1. BE user/membership endpoint contract 확정
2. BE error code/DTO/port/repository/usecase/router 추가
3. membership state transition 구현
4. owner add 구현
5. self-lockout/last owner/hard delete 방지
6. Dashboard BFF users routes 추가
7. Dashboard type/mapper/API client 추가
8. `/users`를 `app/(dashboard)/users/page.tsx`로 이동하고 목업 제거
9. Sidebar에 user management 메뉴 추가
10. Cloudflare Access 현재 방식 기준으로 dashboard auth 처리
11. Bearer token 발급/login 구현 제외
12. BE dev dashboard auth integration precondition 문서화
13. BE/dashboard/mobile regression tests 실행

### P1 - 운영 완성도, 선택 작업

1. production fallback email auth 제거 또는 explicit local-only guard
2. audit actor email/member id 기록 정책 수립
3. dashboard-created pending member와 future mobile social login merge/claim 정책 설계
4. user search 성능 index migration 검토
5. Recent Events control log visibility 별도 작업 착수

P1에서도 Cloudflare Access JWT를 BE에서 직접 검증하거나 BFF-only service secret으로 BE dashboard auth를 대체하는 작업은 하지 않는다. dashboard 접근 제어는 Cloudflare Access가 담당하고, TG-194는 users/memberships CRUD 기능 완성을 우선한다.

### P2 - 제품 확장

1. 다점포 active membership 지원 여부 검토
2. role별 dashboard 권한 세분화
3. bulk invite/bulk membership update
4. membership history/audit timeline
5. mobile 사용자에게 admin 변경 알림 또는 재로그인 안내 UX
6. dashboard admin 자체 login/Supabase/OAuth 도입 시 Bearer/token architecture 재설계

## 실제 실행 순서

1. BE RED tests
2. BE DTO/error/port/usecase/repository/router 구현
3. BE targeted GREEN
4. Dashboard contract fixture 작성
5. Dashboard BFF/API/type/mapper 구현
6. Dashboard `/users` UI 구현
7. Dashboard GREEN
8. Mobile auth regression 확인
9. Local integration smoke
10. Docs/release check update

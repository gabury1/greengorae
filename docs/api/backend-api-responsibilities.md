# Backend API Responsibilities

작성일: 2026-06-07
상태: API responsibility draft

## 결론

백엔드는 네 API surface를 분리한다.

```text
/api/v1/auth/*       로그인, 초대코드, 토큰 생명주기
/api/v1/mobile/*     매장 사용자용 모바일 앱 화면 API
/api/v1/dashboard/*  Next.js 웹 대시보드 운영 API
/api/v1/devices/*    허브/디바이스 확인과 명령 API
```

비즈니스 로직, domain service, repository는 공유해도 된다. 하지만 API endpoint와 response DTO는 클라이언트별로 분리한다.

## 공통 원칙

- 모든 JSON API는 `{"status": 200, "data": ..., "message": null}` envelope을 사용한다.
- 모든 API는 `/api/v1` 아래에 둔다.
- 모바일 API는 매장 사용자에게 보여도 되는 정보만 반환한다.
- 대시보드 API는 내부 운영/디버깅에 필요한 자세한 정보를 반환할 수 있다.
- 디바이스 API는 허브/디바이스 통신 확인과 명령 발행에 집중한다.
- URL resource 이름은 복수형을 기본으로 한다.
- 오래된 mobile-app/web-dashboard 문서보다 이 백엔드 문서를 우선한다.
- FastAPI app object graph는 `app/common/container.py`의 `AppContainer`로 묶고, `app/main.py`는 lifespan에서 `app.state.container` 하나만 저장한다.
- Router는 `app.state`에 직접 접근하지 않고 `app/common/dependencies.py`의 `Depends()` provider를 통해 usecase/service/session을 받는다.

## `/api/v1/auth/*`

역할: 사용자 인증, 매장 연결, 토큰 갱신/폐기를 담당한다.

Auth API의 태스크별 목표/완료 기준, port 계약, token 정책, 다른 mobile/dashboard 태스크 대기 조건은 `docs/api/auth-api-task-plan.md`를 구현 기준으로 둔다. 이 문서는 API surface별 책임을 설명하고, 세부 구현 순서는 해당 문서에서 관리한다.

Auth API는 mobile/dashboard가 공통으로 사용할 수 있다. 단, MVP 초기에는 모바일 매장 사용자 인증을 먼저 구현한다. Dashboard admin auth는 Supabase Auth + Google OAuth + platform admin 검증을 사용하는 별도 흐름이며, 세부 기준은 `docs/api/dashboard-api-implementation-plan.md`의 Dashboard Auth section을 따른다.

현재 Auth endpoint는 JWT 발급/검증, refresh token DB row, 초대코드 membership 연결, 현재 세션 확인, Google/Apple/Kakao provider credential 검증을 구현한다. Apple은 iOS only provider로 다루고, Android active provider는 Google/Kakao만 둔다.

프론트 통합 테스트를 위해 `POST /api/v1/auth/dev-token`을 제공한다. 이 endpoint는 `TEMPIO_ENABLE_DEV_AUTH_TOKEN=true`일 때만 켜지고, `X-API-Key`도 함께 요구한다. 운영 로그인 flow가 아니다. 요청 body에 `member_id`와 `store_id`를 주면 기존 active `memberships`를 검증해 토큰을 발급하고, body를 비우면 deterministic dev member/store/membership을 생성 또는 재사용한 뒤 정상 access/refresh token을 발급한다.

Auth DTO는 팀 컨벤션에 따라 `app/core/adapters/inbound/dto/auth_request.py`, `app/core/adapters/inbound/dto/auth_response.py`에 분리한다.

Auth usecase는 팀 컨벤션에 따라 행위 단위로 분리한다.

```text
app/core/application/auth/social_login_usecase.py
app/core/application/auth/dev_auth_token_usecase.py
app/core/application/auth/join_store_usecase.py
app/core/application/auth/refresh_token_usecase.py
app/core/application/auth/logout_usecase.py
app/core/application/auth/get_current_session_usecase.py
```

Router는 FastAPI Request DTO를 받고 `Depends()` provider로 주입된 usecase를 호출하지만, application 계층은 FastAPI나 inbound DTO에 직접 의존하지 않는다.

Auth port는 외부 기술 경계만 둔다. 모든 class에 interface를 만들지 않고, JWT, OAuth provider, DB처럼 application usecase 밖의 구현체가 필요한 곳만 Protocol 기반 port로 둔다.

```text
app/core/ports/auth_repository.py
app/core/ports/auth_token.py
app/core/ports/social_auth.py
```

Auth port 구현체 위치:

```text
app/core/adapters/outbound/jwt_auth_token_service.py
app/core/adapters/outbound/oauth_social_provider_verifier.py
app/core/adapters/outbound/postgres_auth_repository.py
```

구현체 이름 기준:

- `jwt_auth_token_service.py`는 `TokenIssuer`와 `TokenVerifier`를 JWT 라이브러리로 구현한다. DB 통신은 하지 않는다.
- `oauth_social_provider_verifier.py`는 `SocialProviderVerifier`를 구현하고 Google/Apple/Kakao provider credential 검증을 담당한다.
- `postgres_auth_repository.py`는 `AuthRepository`를 Postgres DB 쿼리로 구현한다. `postgres`를 붙이는 이유는 이 파일이 DB 종류가 Postgres인 repository 구현체임을 드러내기 위해서다. port 이름은 기술 독립적인 `AuthRepository`이고, 구현체 이름만 `PostgresAuthRepository`로 둔다.
- `outbound`에 두는 이유는 port 구현체가 application/usecase 밖의 기술 구현이기 때문이다. JWT는 네트워크 I/O는 아니지만 JWT 라이브러리, 서명키, crypto 설정을 다루는 port 구현체이므로 adapter로 둔다. DB 통신을 하는 구현체는 `postgres_auth_repository.py`다.

Auth port 결정:

- Auth usecase와 port는 현재 레포 스타일에 맞춰 sync로 시작한다.
- DB 쪽 port는 기능별 repository로 쪼개지 않고 `AuthRepository` 하나로 둔다.
- `AuthRepository`는 `members`, `memberships`, `stores`, `store_invitations`, `refresh_tokens` 관련 Auth DB 계약을 담당한다.
- `AuthRepository`의 입출력 dataclass는 `app/core/ports/auth_repository.py` 안에 같이 둔다. 현재는 AuthRepository 전용 모델이므로 별도 `ports/models/auth.py`로 분리하지 않는다.
- `join-store`의 초대코드 검증, membership 생성, 초대코드 사용 처리는 `AuthRepository`의 transaction 단위 메서드 하나로 묶는다.
- `TokenIssuer`와 `TokenVerifier`는 분리한다.
- refresh token `jti`/`token_id`는 usecase가 만들고, `refresh_tokens.id`와 JWT payload `jti`에 같은 값을 사용한다.
- `TokenVerifier`는 dict가 아니라 dataclass claim 객체를 반환한다.
- `SocialProviderVerifier`는 provider credential 검증 결과를 `SocialAccount` dataclass로 반환한다. `email`, `display_name`은 provider 정책과 동의항목 차이 때문에 nullable로 둔다.
- Authorization bearer token 문자열 추출은 FastAPI dependency에서 하고, token 검증은 usecase에서 `TokenVerifier`로 처리한다.

Port 내부 모델은 API Request/Response DTO가 아니다. HTTP request/response shape은 `app/core/adapters/inbound/dto/`에 두고, port 내부 모델은 usecase와 adapter 사이의 내부 계약으로 둔다.

예상 port model:

```text
app/core/ports/auth_token.py
  AccessTokenClaims
  RefreshTokenClaims
  JoinStoreTokenClaims
  TokenIssuer
  TokenVerifier

app/core/ports/social_auth.py
  SocialAccount
  SocialProviderVerifier

app/core/ports/auth_repository.py
  AuthMember
  AuthMembership
  AuthMembershipContext
  AuthStore
  AuthInvitation
  AuthRefreshToken
  AuthRepository
```

`AuthRepository` method 결정:

- `AuthMember` port model은 `id`, `email`, `name`, `oauth_provider`, `status`, `withdrawn_at`만 가진다.
- `AuthMember.name`은 DB `members.name`을 그대로 반영하고, API response의 `display_name`은 usecase/router DTO 조립 시 매핑한다.
- `oauth_subject`는 login identity 조회 조건으로만 쓰고, port model에는 넣지 않는다.
- `AuthStore` port model은 `id`, `name`, `address`, `status`만 가진다.
- `AuthStore.address`는 DB `stores.address`가 필수 컬럼이므로 nullable로 두지 않는다.
- `region`은 auth 판단과 auth response에 쓰지 않으므로 port model에는 넣지 않는다.
- `AuthMembership` port model은 `id`, `member_id`, `store_id`, `store_role`, `status`만 가진다.
- `AuthMembership`에는 `created_at`, `updated_at` 같은 감사 필드를 넣지 않는다.
- `AuthMembershipContext` port model은 `member`, `store`, `membership`을 가진다.
- active membership 조회는 membership row만 반환하지 않고 `AuthMembershipContext`로 `AuthMember`, `AuthStore`, `AuthMembership`을 함께 반환한다.
- `AuthInvitation` port model은 `id`, `store_id`, `invite_role`, `expires_at`, `revoked_at`, `used_at`만 가진다.
- `store_invitations`에는 status 컬럼이 없으므로 invitation 유효성은 `revoked_at`, `used_at`, `expires_at`로 판단한다.
- `code_hash`는 DB 조회 조건이고, `created_by_member_id`, `created_at`은 감사 필드이므로 `AuthInvitation` port model에는 넣지 않는다.
- `AuthRefreshToken` port model은 `id`, `member_id`, `expires_at`, `revoked_at`만 가진다.
- `AuthRefreshToken.id`는 refresh JWT payload의 `jti`와 같은 값이다.
- `join-store` transaction method도 `AuthMembershipContext`를 반환한다.
- active membership은 MVP에서 member당 1개 store로 제한하며, DB partial unique와 join-store transaction 조건으로 방어한다.
- repository가 API response DTO를 만드는 것은 아니다. transaction 결과로 확정된 "member가 어느 store에 어떤 role로 active 연결되었는가"라는 DB context를 반환하는 것이다.
- usecase는 반환된 context로 access token을 발급하고 API response data를 조립한다.
- `social-login`의 member 조회/생성은 `find_or_create_member_by_oauth(...)` 단일 메서드로 처리한다. 같은 OAuth identity로 동시에 로그인 요청이 들어와도 중복 member가 생기지 않도록 DB unique constraint/upsert를 repository 구현에서 처리한다.
- refresh token rotate는 `rotate_refresh_token(...)` transaction 메서드 하나로 처리한다. 기존 refresh token revoke와 새 refresh token row 생성을 usecase가 두 번 호출하지 않는다.
- logout용 refresh token 폐기는 `revoke_refresh_token(...)`으로 별도 유지한다.

예상 method:

```text
AuthRepository.find_or_create_member_by_oauth(...)
AuthRepository.find_active_membership_context_by_member_id(...)
AuthRepository.find_active_membership_context_by_member_id_and_store_id(...)
AuthRepository.use_invitation_to_create_membership(...)
AuthRepository.create_refresh_token(...)
AuthRepository.find_refresh_token(...)
AuthRepository.rotate_refresh_token(...)
AuthRepository.revoke_refresh_token(...)
```

확정한 구현 전제:

- MVP Auth에는 별도 `/auth/signup`, `/auth/login` endpoint를 두지 않는다.
- `POST /api/v1/auth/social-login` 하나가 OAuth identity 기준으로 기존 member login과 신규 member record 생성을 모두 처리한다.
- access token과 refresh token은 JWT로 간다.
- JWT payload에는 token 종류를 구분하기 위해 `token_type`을 넣는다. 허용값: `access`, `refresh`, `join_store`.
- JWT payload의 member 식별자는 표준 claim인 `sub`를 사용한다. Python claim dataclass에서는 `member_id`로 변환해 사용한다.
- access token payload에는 `token_type=access`, `sub`, `store_id`, `store_role`, `exp`를 넣는다.
- access token claim은 빠른 context hint로 쓰고, 최종 권한 근거는 DB 재검증으로 둔다.
- access token TTL은 15분이다.
- refresh token TTL은 60일이다.
- refresh token payload에는 `token_type=refresh`, `jti`, `sub`, `exp`를 넣는다.
- refresh token JWT의 `jti`는 `refresh_tokens.id`와 같게 둔다.
- refresh 시 refresh token은 rotate한다.
- refresh 시 DB에서 `members.status`, `members.withdrawn_at`, active membership, store status를 다시 확인한다. suspended/withdrawn member, archived membership, ACTIVE/ONBOARDING이 아닌 store이면 refresh를 실패 처리한다.
- provider credential 실제 검증은 `OAuthSocialProviderVerifier`가 담당한다.
- active membership은 MVP에서 member당 1개 store로 제한한다.
- invite code hash는 normalize 후 HMAC-SHA256으로 계산한다.
- JWT 설정은 `Settings`에 `jwt_secret_key`, `jwt_algorithm`, `access_token_ttl_minutes`, `refresh_token_ttl_days`, `join_store_token_ttl_minutes`, `invite_code_hash_secret`, `enable_dev_auth_token`으로 둔다. 실제 env 이름은 `TEMPIO_` prefix가 붙는다.
- `jwt_secret_key`와 `invite_code_hash_secret`은 분리한다.
- active membership이 없을 때 내려주는 `join_store_token`은 join-store 전용 short-lived JWT다. TTL은 10분이다.
- `join_store_token`은 별도 DB 테이블을 만들지 않고, payload에는 `token_type=join_store`, `sub`, `exp`만 둔다. `purpose`는 `token_type`과 중복되므로 넣지 않는다.
- 중요한 mutation API는 access token claim만 믿지 않고 DB에서 active membership/role을 재검증한다. 예: 설정 변경, 수동 제어, 초대코드 발급, 권한 변경.

### `POST /api/v1/auth/social-login`

소셜 provider credential을 백엔드 세션으로 교환한다. 이 endpoint는 별도 signup/login 분리 없이 login-or-create로 동작한다.

해야 할 일:

- provider 값을 검증한다. MVP 지원 provider는 `google`, `apple`, `kakao`다.
- provider credential을 검증한다.
- `members.oauth_provider + oauth_subject`가 이미 있으면 기존 member login으로 처리한다.
- `members.oauth_provider + oauth_subject`가 없으면 신규 member record를 생성한다.
- active `memberships`가 있으면 app session으로 보고 `access_token`, `refresh_token`, `store_id`, `store_role`을 반환한다.
- active membership이 없으면 아직 매장에 연결되지 않은 member로 보고, 매장 초대코드 입력에 사용할 short-lived `join_store_token`을 반환한다.
- MVP에서는 active membership을 member당 1개 store로 제한한다.

데이터 출처:

- `members`
- `memberships`
- `refresh_tokens`

### `POST /api/v1/auth/join-store`

소셜 로그인은 되었지만 매장에 연결되지 않은 사용자를 초대코드로 매장 membership에 연결한다.

해야 할 일:

- `join_store_token`을 검증한다.
- 초대코드는 입력값을 normalize한 뒤 HMAC-SHA256 hash로 조회한다.
- 초대코드가 존재하고, 만료되지 않았고, 이미 사용/폐기되지 않았는지 확인한다.
- `memberships`를 생성한다.
- owner 초대코드는 기존 active owner가 있어도 사용할 수 있으며, 새 사용자를 추가 owner로 만든다.
- 성공 시 app access/refresh token을 발급한다.

데이터 출처:

- `store_invitations`
- `members`
- `memberships`
- `refresh_tokens`

### `POST /api/v1/auth/dev-token`

로컬/스테이징 프론트 통합 테스트용으로 기존 active membership의 app access/refresh token을 발급한다.

켜는 조건:

- `TEMPIO_ENABLE_DEV_AUTH_TOKEN=true`
- `TEMPIO_API_KEY`가 설정되어 있어야 한다.
- 요청에 `X-API-Key: <TEMPIO_API_KEY>`를 포함해야 한다.

Request:

```json
{
  "member_id": "018ff6f2-7b4a-7000-8d84-54c93f5b8a67",
  "store_id": "018ff6f2-7b4a-7000-8d84-54c93f5b8a68"
}
```

Body를 비우면 기본 dev identity를 사용한다.

```json
{}
```

해야 할 일:

- dev-token 기능 flag와 API key를 검증한다.
- `member_id + store_id`가 있으면 active membership context를 조회한다.
- body가 비어 있으면 deterministic dev member/store/membership context를 생성 또는 재사용한다.
- member가 active이고, store가 `ACTIVE`이고, membership이 active인지 확인한다.
- 성공 시 일반 app session과 같은 access token, refresh token을 발급하고 `refresh_tokens` row를 생성한다.
- flag가 꺼져 있으면 404로 실패한다.

데이터 출처:

- `members`
- `stores`
- `memberships`
- `refresh_tokens`

### `POST /api/v1/auth/refresh`

refresh token으로 새 access token을 발급한다.

해야 할 일:

- refresh token이 존재하고, 만료되지 않았고, revoke되지 않았는지 확인한다.
- 기존 refresh token은 rotate한다. 기존 row는 `revoked_at`을 기록하고 새 row를 생성한다.
- 새 access token과 refresh token을 반환한다.

데이터 출처:

- `refresh_tokens`
- `members`

### `POST /api/v1/auth/logout`

refresh token을 폐기한다.

해야 할 일:

- refresh token을 revoke 처리한다.
- 이미 revoked 된 refresh token도 logout에서는 idempotent 성공으로 처리한다.
- invalid/expired refresh token은 인증 오류로 실패한다.
- 클라이언트는 서버 응답 실패와 무관하게 local secure storage를 비운다.

데이터 출처:

- `refresh_tokens`

### `GET /api/v1/auth/me`

현재 access token 기준의 member와 active store membership context를 반환한다.

해야 할 일:

- Authorization bearer access token을 검증한다.
- token subject의 member를 조회한다.
- active membership을 조회한다.
- MVP에서는 active membership을 member당 1개 store로 제한한다.
- member가 없거나, member가 suspended/withdrawn 상태이거나, membership이 archived이거나, store status가 ACTIVE 또는 ONBOARDING이 아니면 인증/권한 오류로 처리한다.
- 응답은 `member`, `store`, `membership`을 분리한 nested object로 반환한다.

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
    "name": "A PC방",
    "address": "서울시 ..."
  },
  "membership": {
    "role": "owner",
    "status": "active"
  }
}
```

데이터 출처:

- `members`
- `stores`
- `memberships`

## `/api/v1/mobile/*`

역할: 매장 사용자용 모바일 앱이 보는 화면 데이터를 제공한다.

Mobile API는 사용자에게 raw command id, raw ACK, 내부 제어 판단 로그, 디바이스 디버그 정보를 그대로 노출하지 않는다. 화면에 필요한 user-facing read model로 조립해서 반환한다.

Mobile API의 endpoint별 request/response shape, validation rule, projection rule, 테스트 기준은 `docs/api/mobile-api-implementation-plan.md`를 구현 기준으로 둔다. Mobile 태스크의 목표/완료 기준과 auth/dashboard/device 태스크 경계는 `docs/api/mobile-api-task-plan.md`를 따른다. 이 문서는 API surface별 책임을 설명하고, 세부 구현 순서는 해당 문서에서 관리한다.

Mobile API는 auth 구현이 다음 세션 계약을 제공한다고 가정한다. Mobile 라우터와 usecase는 token parsing, JWT 검증, member/membership 조회를 직접 구현하지 않고 `CurrentSession`만 입력으로 받는다.

```text
CurrentSession
- member_id: str
- store_id: str
- store_role: str
```

FastAPI inbound에서는 `app/common/dependencies.py`의 session dependency가 `Authorization: Bearer <access_token>` 헤더를 `GetCurrentSessionUsecase`로 넘기고, auth 계층이 검증된 `CurrentSession`을 반환한다. Mobile usecase는 `session.member_id`, `session.store_id`, `session.store_role`을 기준으로 store-scoped 데이터를 조회/변경한다.

### `GET /api/v1/mobile/home`

Home 탭에 필요한 현재 매장 상태를 한 번에 반환한다.

해야 할 일:

- access token에서 member와 active membership을 해석한다.
- member가 접근 가능한 store만 조회한다.
- 매장 이름, 자동제어 상태, 최신 온도/습도, freshness, comfort, control, 절감 추정, quick alert를 조립한다.
- Home 센서는 온도와 습도만 고정 반환한다.
- `summary` 묶음은 쓰지 않고, 역할이 명확한 `comfort`, `control` object로 나눈다.
- `comfort.status`는 최신 실내 온도와 active control policy의 목표 온도 범위로 계산한다.
- `automation.status`는 `running`, `inactive`만 사용한다. 매장 전체가 멈춘 상태를 뜻하는 값은 없다.
- 자동제어를 멈춘 사실은 매장이 아니라 구역 단위이고, Home 응답이 아니라 `zone_operation_modes`가 진다. 구역마다 `AUTO`/`MANUAL` 지시가 쌓이고, 지금 어느 모드인지는 그 구역의 살아 있는 마지막 지시가 낸다. 복귀 예약은 미래 시각의 `AUTO` 지시 한 행이다.
- `freshness.status`는 `fresh`, `delayed`, `stale`, `no_data`만 사용한다. `offline`은 앱 네트워크 상태라 API 응답값으로 쓰지 않는다.
- `control.last_applied_at`은 최신 `device_commands.status = ACKED` 시각으로 잡는다.
- 절감 추정은 실측처럼 표현하지 않고 `estimated_kwh`, `confidence`, `is_metered: false`를 함께 반환한다.
- 절감 근거가 부족하면 `estimated_kwh = null`, `confidence = "insufficient_data"`, `is_metered = false`로 반환한다.
- `quick_alert`는 Home에 보여줄 가장 중요한 알림 하나만 반환하고, 없으면 null이다.
- 세부 상태값과 edge case는 `docs/api/mobile-api-implementation-plan.md`의 Home section을 따른다.

데이터 출처:

- `stores`
- `memberships`
- `aircons`
- `nodes`
- `sensor_readings`
- `control_policies`
- `device_commands`

### `POST /api/v1/mobile/feedback`

매장 사용자의 quick feedback을 저장하고, 그 누름이 존을 달고 오면 누른 시각에 전환점을 세운 뒤 그 요일에서 그 시각 뒤에 오는 전환점을 전부 한 걸음 민다. mobile quick action은 `down`, `up` 두 가지만 받는다.

해야 할 일:

- access token에서 member와 store를 확인한다.
- `type`을 검증한다. 허용값: `down`, `up`.
- API 입력값은 DB 저장 시 `STEP_DOWN`, `STEP_UP`으로 매핑한다. 옛 표기(`hot`, `cold`, `pause`)와 옛 저장값(`TOO_HOT`, `TOO_COLD`, `PAUSE_AUTOMATION`)을 받는 길은 없다. 모르는 값은 422다.
- `zone_id`는 optional이다. 앱에 존 선택 화면이 아직 없으므로 안 보내는 것이 정상이고, 그때 `comfort_feedback.zone_id`는 NULL로 남는다. 보냈으면 그 존이 세션의 store 것인지 확인하고, 아니면 `ZONE_NOT_IN_STORE`로 거절하며 아무것도 저장하지 않는다.
- `comfort_feedback` row에는 특정 에어컨, 센서값, 처리 상태를 직접 연결하지 않고 누가/어느 매장에서/어느 존에서/어떤 피드백을/언제 눌렀는지만 저장한다.
- `down`/`up`은 손님이 누른 조정 방향으로 저장한다. 값이 체감이 아니라 방향이라, 조정 방향을 읽는 쪽이 저장값에서 바로 읽는다.
- 자동/수동 전환은 이 창구가 아니다. `POST /api/v1/mobile/zones/{zone_id}/operation-mode`가 담당하고, 제어 경로는 `comfort_feedback`을 읽지 않는다.
- `zone_id`와 함께 오면 같은 트랜잭션에서 시간표를 민다. 누른 시각에 전환점을 세우고(그 좌표에 이미 있으면 그 행을 고친다), 같은 요일에서 그 시각 뒤에 오는 전환점의 `setpoint_c`를 전부 같은 폭으로 조정한다. 끄기(`setpoint_c`가 null)인 전환점은 건너뛴다 — 밀 값이 없고, 밀면 안 켜는 시간대에 온도가 선다. 이력은 `zone_schedule_changes`에 `cause=FEEDBACK`으로 한 묶음(`group_id`)이고, 새로 세운 좌표가 `kind=CREATED`, 민 좌표가 `kind=UPDATED`다. `hold_minutes`로 온 묶음에는 창 끝 복귀 좌표의 `CREATED` 행이 하나 더 있고, 그 `before_c`/`after_c`는 누른 방향의 반대 한 걸음이다. 그래서 사장님이 누른 줄은 묶음에서 좌표가 가장 이른 `FEEDBACK` 줄로 읽는다. 원장/시간표/이력 셋이 한 경계 안이라 일부만 남는 상태가 없다.
- 누른 시각이 꺼진 구간(앞선 전환점이 없거나 `setpoint_c`가 null)이면 전환점을 세우지 않는다. 이 판정이 제일 먼저다 — 안 하면 영업이 끝난 시각의 누름이 꺼져 있어야 할 시간에 전환점을 세워 그때 에어컨이 켜진다. 접수는 그대로 성공하고 응답 `schedule.outcome = "OFF_RUN"`으로 그 사실을 내린다.
- 밀었으면 `"APPLIED"`와 함께 `setpoint_c`(누른 좌표의 조정 후 값), 확장 손잡이인 `group_id`, 이 조정이 효력을 잃는 시각인 `effective_until`, 그 사이에 냉방이 꺼지는 전환점이 끼었는지를 말하는 `interrupted_by_off_run`을 내린다. 좌표(요일·시각)는 싣지 않는다 — 그것을 읽는 곳은 이력 조회 API다. `zone_id`가 없으면 `schedule`은 null이다.
- 거절은 전부 저장 앞이다. 민 전환점 가운데 하나라도 조정 후 값이 안전 범위 밖이면 통째로 `ZONE_SCHEDULE_LIMIT_REACHED`로 409이고, 어느 좌표가 막았는지를 `detail`에 싣는다. 직전에 그 존의 시간표를 민 뒤로 아직 덜 기다렸으면 `ZONE_SCHEDULE_COOLDOWN`으로 429다. 두 경우 모두 `comfort_feedback`에도 `zone_schedules`에도 아무것도 남기지 않는다.
- 두 타입 모두 즉시 AC command를 발행하지 않는다. 시간표를 미는 것과 명령을 쏘는 것은 다른 일이다.
- Recent events에 노출 가능한 user-facing event source가 되도록 저장한다.

데이터 출처:

- `comfort_feedback`
- `memberships`
- `zones`
- `zone_schedules`
- `zone_schedule_changes`

### `GET /api/v1/mobile/recent-events`

매장 사용자가 이해할 수 있는 최근 조치 목록을 반환한다.

해야 할 일:

- raw table row를 그대로 반환하지 않는다.
- 자동제어 적용, 피드백 반영 같은 user-facing event로 projection한다.
- `control_decisions`는 직접 노출하지 않는다.
- raw ACK, command id, 내부 오류 상세, Slack delivery status는 노출하지 않는다.
- 내부 MQTT 상태인 `PENDING`, `SENT`, `EXPIRED`는 앱에 노출하지 않는다.
- 1도 내리기/1도 올리기 요청은 "요청 접수"가 아니라 "요청 반영"으로 보여준다.
- 자동제어 적용은 어떤 설정을 넣었는지, 몇 도로 설정했는지 보여준다. 예: `자동제어가 냉방 25도로 설정`.
- cursor pagination 또는 limit 기반 pagination을 제공한다. MVP 기본은 `limit=20`, 최대 `50`.
- `comfort_feedback`, `device_commands` projection 세부 규칙은 `docs/api/mobile-api-implementation-plan.md`의 Recent Events section을 따른다.

데이터 출처:

- `control_decisions`는 `device_commands.decision_id`를 통해 자동제어 여부를 보조 판단할 때만 사용하고, recent event source로 직접 노출하지 않는다.
- `device_commands`
- `comfort_feedback`

### `GET /api/v1/mobile/settings`

모바일 Settings 화면에 필요한 운영 설정을 반환한다.

해야 할 일:

- 목표 온도 범위/영업시간/휴무일을 반환한다.
- 목표 온도 범위는 활성 `control_policies`(store-level)에서 읽어 반환하고, `PUT /settings/temperature-range`로 기존 정책을 갱신한다. 활성 정책이 없으면 `GET`은 `temperature_range: null`로 내리고 영업시간만 서빙하지만, `PUT`은 생성하지 않고 `MOBILE_SETTINGS_NOT_FOUND`로 실패한다. 정상 신규 매장은 `POST /dashboard/stores`에서 기본 store-level 정책(24~26°C, default 25°C)을 함께 생성한다. (2026-07-03 복구 — 이전엔 내부 정책으로만 관리하며 미노출이었음)
- Settings endpoint는 설정 준비/수정을 위해 일반 mobile session gate와 분리한다. access token, active member, active membership은 검증하지만 `stores.status`는 `ACTIVE/ONBOARDING/INACTIVE/ARCHIVED` 모두 허용한다.
- 사용자의 store membership 권한에 따라 수정 가능 여부를 함께 내려줄 수 있다. (현재 usecase 레이어는 store_role 쓰기 권한을 강제하지 않음 — 모바일 mutation 공통 선재 갭)

데이터 출처:

- `stores.business_hours`
- `memberships`

### `PUT /api/v1/mobile/settings/business-hours`

요일별 영업시간과 휴무일을 저장한다.

해야 할 일:

- 사용자 권한을 확인한다.
- settings 전용 session gate로 access token, active member, active membership은 검증하지만 `stores.status`는 보지 않는다.
- store row가 있으면 `stores.status`와 무관하게 저장한다. store row가 없을 때만 `MOBILE_SETTINGS_NOT_FOUND`로 처리한다.
- 7개 요일이 모두 포함되어 있는지 검증한다.
- 휴무일은 open/close가 모두 null이어야 한다.
- 영업일은 open/close가 모두 있어야 한다.
- `24:00`은 close에만 허용한다.
- 24시간 운영은 `00:00~24:00`만 지원한다.
- 자정 넘김 영업시간은 MVP에서 지원하지 않는다.
- 특정일 예외 휴무/특별 영업시간 `overrides`는 MVP에 포함한다.
- closed day와 override normalize 규칙은 `docs/api/mobile-api-implementation-plan.md`의 Business Hours section을 따른다.

데이터 출처:

- `stores.business_hours`

## `/api/v1/dashboard/*`

역할: Next.js 웹 대시보드가 호출하는 내부 운영 API를 제공한다.

Dashboard API는 모바일보다 더 자세한 디바이스 상태, 센서 로그, 명령 로그, ACK 상태를 반환할 수 있다. 단, 이 API도 백엔드 JSON API이므로 Next.js 화면 렌더링 자체는 담당하지 않는다.

Dashboard API의 endpoint별 request/response shape, validation rule, projection rule, 테스트 기준, 다른 태스크 대기 조건은 `docs/api/dashboard-api-implementation-plan.md`를 구현 기준으로 둔다. 이 문서는 API surface별 책임을 설명하고, 세부 구현 순서는 해당 문서에서 관리한다.

Dashboard API endpoints:

```text
GET  /api/v1/dashboard/stores
POST /api/v1/dashboard/stores
GET  /api/v1/dashboard/stores/{store_id}
POST /api/v1/dashboard/stores/{store_id}/invitations
DELETE /api/v1/dashboard/stores/{store_id}/invitations
GET  /api/v1/dashboard/stores/{store_id}/readings
GET  /api/v1/dashboard/stores/{store_id}/commands
POST /api/v1/dashboard/stores/{store_id}/commands
GET  /api/v1/dashboard/stores/{store_id}/savings-estimate
```

Dashboard API의 공통 경계:

- Dashboard DTO는 `app/core/adapters/inbound/dto/dashboard_request.py`, `app/core/adapters/inbound/dto/dashboard_response.py`에 분리한다.
- Dashboard usecase는 `app/core/application/dashboard/` 아래에 둔다.
- Router는 FastAPI Request DTO와 path/query parameter를 받고 `Depends()` provider로 주입된 usecase를 호출한다.
- Application 계층은 FastAPI나 inbound DTO에 직접 의존하지 않는다.
- Auth, Mobile, Device/MQTT, 자동제어 태스크에서 아직 만들지 않은 기능은 dashboard task에서 임의 구현하지 않고 `docs/api/dashboard-api-implementation-plan.md`의 대기 조건을 따른다.

Dashboard auth and data source:

- Edge 계층에서 IP allowlist를 적용한다. 우선순위는 Cloudflare Access 또는 Vercel Trusted IPs/WAF다.
- Next.js 대시보드는 Supabase Auth + Google OAuth로 로그인한다.
- `/api/dashboard/*` route handler는 로그인 세션을 확인한 뒤 Supabase access token을 FastAPI `/api/v1/dashboard/*`로 전달한다.
- FastAPI dashboard API는 전달받은 Supabase JWT를 직접 검증하고, 현재 DB의 `members.is_platform_admin = true`인 active member만 dashboard admin으로 허용한다.
- Dashboard auth 설정 env는 `TEMPIO_SUPABASE_PROJECT_URL`, `TEMPIO_SUPABASE_ANON_KEY`, `TEMPIO_SUPABASE_JWT_ISSUER`, `TEMPIO_SUPABASE_JWT_AUDIENCE`다.
- 현재 FastAPI 구현은 Supabase `/auth/v1/user` 서버 검증과 token payload issuer/audience/expiry 확인을 함께 사용한다.
- 별도 `dashboard_admins` 테이블이나 `DASHBOARD_ALLOWED_EMAILS` env allowlist는 두지 않는다.
- Dashboard admin auth는 `/api/v1/auth/*` endpoint가 아니다. `auth_router.py`에 dashboard login endpoint를 만들지 않는다.
- Dashboard admin auth 구현 책임은 dashboard/security task에 둔다. FastAPI dependency는 `app/common/dependencies.py`의 `get_dashboard_admin_session(...)`, usecase는 `app/core/application/dashboard/verify_dashboard_admin_usecase.py`에 둔다.
- Supabase token verifier port는 `app/core/ports/dashboard_auth.py`, 구현체는 `app/core/adapters/outbound/supabase_dashboard_token_verifier.py`에 둔다.
- `members`의 platform admin 조회와 pending row subject binding은 `app/core/adapters/outbound/postgres_dashboard_admin_repository.py`에 둔다.
- Dashboard API는 현재 구현된 MVP DB schema 기준으로 구현한다.
- `runtime.sensor_reports`, `runtime.command_logs`는 디바이스 E2E 확인용이며 dashboard source of truth가 아니다.

현재 구현 상태:

| Endpoint | 상태 | 비고 |
| --- | --- | --- |
| `GET /api/v1/dashboard/stores` | 1차 구현됨 | `stores`, `hubs`, `aircons`, `nodes` 기반 |
| `POST /api/v1/dashboard/stores` | 구현됨 | 매장 생성, 기본 store-level 정책 생성, 옵션으로 owner 연결 키 동시 발급 |
| `GET /api/v1/dashboard/stores/{store_id}` | 1차 구현됨 | store 상세, aircons, hubs, nodes, store 기본 policy |
| `POST /api/v1/dashboard/stores/{store_id}/invitations` | 구현됨 | owner 연결 키 발급 |
| `DELETE /api/v1/dashboard/stores/{store_id}/invitations` | 구현됨 | 현재 미사용 owner 연결 키 폐기 |
| `GET /api/v1/dashboard/stores/{store_id}/readings` | 1차 구현됨 | `sensor_readings`, `nodes`, `aircons` 기반 |
| `GET /api/v1/dashboard/stores/{store_id}/commands` | 1차 구현됨 | `device_commands` 기반 |
| `POST /api/v1/dashboard/stores/{store_id}/commands` | skeleton | auth/MQTT/command 기록 계약 확정 후 구현 |
| `GET /api/v1/dashboard/stores/{store_id}/savings-estimate` | skeleton | 문서 확정 후 구현 |

Endpoint별 책임:

- `GET /api/v1/dashboard/stores`: 매장 목록과 장비 online count를 반환한다. 매장 데이터가 없으면 빈 배열을 반환한다.
- `POST /api/v1/dashboard/stores`: 매장을 생성하고 기본 store-level `control_policies` row를 함께 만든다(`aircon_id=null`, `status='ACTIVE'`, 목표 24~26°C, default 25°C). `issue_owner_invitation=true`이면 owner 연결 키를 같은 응답에 한 번만 포함한다.
- `GET /api/v1/dashboard/stores/{store_id}`: 매장 상세, active owner 목록(`owners`)과 호환용 첫 owner 요약(`owner`), 에어컨 목록, 허브 목록, 노드 목록, store 기본 자동제어 정책을 반환한다. store_id가 없으면 404를 반환한다.
- `POST /api/v1/dashboard/stores/{store_id}/invitations`: owner 연결 키를 발급한다. 키는 8자리 대문자/숫자이고 7일 후 만료되며, 평문은 응답에서 한 번만 반환하고 DB에는 HMAC hash만 저장한다. 기존 active owner가 있어도 발급 가능하며, 새 사용자는 기존 owner를 유지한 채 추가 owner가 된다.
- `DELETE /api/v1/dashboard/stores/{store_id}/invitations`: 현재 미사용·미폐기·미만료 owner 연결 키를 `revoked_at`으로 폐기한다. 이미 폐기됐거나 만료된 키만 있으면 `revoked_count=0`으로 성공한다.
- `GET /api/v1/dashboard/stores/{store_id}/readings`: store에 속한 `SENSOR_NODE`의 `sensor_readings`를 최신순으로 반환한다. 1차 구현에서는 `limit`만 적용하고 `next_cursor = null`을 반환한다.
- `GET /api/v1/dashboard/stores/{store_id}/commands`: store에 연결된 `device_commands`와 ACK 상태를 반환한다. 1차 구현에서는 `limit`만 적용하고 `next_cursor = null`을 반환한다.
- `GET /api/v1/dashboard/stores/{store_id}/savings-estimate`: ACK 된 자동제어 판단의 `reasoning.avoided_runtime_min`과 `aircons.rated_kw`를 기준으로 절감 추정을 반환한다. 실측 전력량계가 없으므로 `is_metered = false`다.
- `POST /api/v1/dashboard/stores/{store_id}/commands`: 대시보드 수동 제어 요청을 `dashboard_ac_control_requests`에 기록하고, 실제 장치 명령을 `device_commands`에 `command_type='IR_SEND'`로 기록한 뒤 기존 MQTT `IR_SEND` payload 계약으로 publish를 요청한다.
- Manual control request target은 `aircon_id` 기준으로 받는다. backend가 해당 aircon이 store에 속하는지 확인한 뒤 연결된 IR node 또는 hub command target을 찾는다.
- Manual control request body의 목표 온도 필드는 현재 DTO 기준 `target_temp_c`다.
- MQTT publish 실패 시에도 `dashboard_ac_control_requests` row와 `device_commands(status='FAILED')` row를 남긴다.
- MQTT publish 실패 시 API는 HTTP/envelope 성공 응답을 유지하고 `data.status = "FAILED"`를 반환한다.

Savings estimate 기준:

- `period`는 1차 구현에서 `today`만 지원한다. 그 외 값은 `DASHBOARD_INVALID_PERIOD`로 400을 반환한다.
- `device_commands.status = 'ACKED'`인 명령만 실제 적용된 절감 후보로 본다.
- `COOL_OFF`, `FAN_ONLY`는 냉방 런타임 회피 후보로 본다.
- `HEAT_ON`, `COOL_ON`, `MAINTAIN`은 냉방 절감 후보에서 제외한다.
- `ADJUST_TEMP`는 1차 구현에서는 제외한다.
- `avoided_runtime_min`은 savings API가 임의로 계산하지 않는다. 자동제어 로직이 `control_decisions.reasoning.avoided_runtime_min`에 저장해야 한다.
- `assumed_power_kw`는 절감 후보로 사용된 decision 대상 aircon의 `aircons.rated_kw` 합계다.
- `reasoning.avoided_runtime_min` 또는 `aircons.rated_kw`가 없으면 `estimated_kwh = null`, `confidence = "insufficient_data"`를 반환한다.

다른 태스크 대기 조건:

- Dashboard/security 태스크가 dashboard admin 인증 dependency를 아직 만들지 않았으면 dashboard mutation은 auth 구현을 직접 만들지 않는다.
- Dashboard read-only endpoint는 auth dependency가 준비되지 않았다는 이유만으로 구현을 대기하지 않는다. production route 보호 연결은 dashboard/security dependency 완료 후 붙인다.
- 자동제어 태스크가 `control_decisions.reasoning.avoided_runtime_min`을 아직 저장하지 않으면 savings API가 절감 시간을 직접 만들지 않는다.
- 기존 Device/MQTT publisher의 `IR_SEND` payload 계약을 찾을 수 없으면 manual control이 임의 MQTT 계약을 만들지 않는다.
- Mobile 태스크가 user-facing projection을 아직 만들지 않았으면 dashboard 태스크가 mobile DTO나 mobile event projection을 만들지 않는다.

## `/api/v1/devices/*`

역할: 허브/디바이스 통신 확인, 명령 테스트, MQTT/Postgres E2E 확인을 담당한다.

담당: 디바이스 API 담당.

Device API는 제품 화면용 API가 아니라 디바이스 연동 확인 API다. 모바일/대시보드가 사용자 화면 데이터를 만들 때 이 API를 직접 호출하는 구조로 설계하지 않는다.

### `GET /api/v1/devices/reports`

최근 디바이스 sensor report history를 반환한다.

현재 구현됨.

해야 할 일:

- runtime sensor report history를 반환한다.
- 디버그/확인용 API이므로 raw-ish 필드를 유지할 수 있다.

데이터 출처:

- `runtime.sensor_reports`

### `POST /api/v1/devices/hubs/{hub_id}/command`

허브에 command list를 발행한다.

현재 구현됨.

해야 할 일:

- `X-API-Key`를 검증한다.
- command payload를 MQTT로 publish한다.
- command log를 저장한다.

데이터 출처:

- `runtime.command_logs`
- MQTT publisher port

### `POST /api/v1/devices/hubs/{hub_id}/status`

허브 상태 요청 command를 발행한다.

현재 구현됨.

해야 할 일:

- `X-API-Key`를 검증한다.
- hub status command를 MQTT로 publish한다.
- command log를 저장한다.

데이터 출처:

- `runtime.command_logs`
- MQTT publisher port

### `GET /api/v1/devices/hubs/{hub_id}/commands`

허브별 command log를 반환한다.

현재 구현됨.

해야 할 일:

- 특정 hub의 최근 command log를 반환한다.
- pending, success, fail, timeout 상태를 구분한다.

데이터 출처:

- `runtime.command_logs`

### `POST /api/v1/devices/hubs/{hub_id}/test`

허브/노드 테스트 command를 발행한다.

현재 구현됨.

해야 할 일:

- `X-API-Key`를 검증한다.
- target과 LED 테스트 옵션을 command로 발행한다.
- 생성된 cmd_id를 반환한다.

데이터 출처:

- `runtime.command_logs`
- MQTT publisher port

## 구현 우선순위

현재 mobile 구현 후속 순서는 `docs/api/mobile-api-implementation-plan.md`를 따른다.

1. Mobile business hours update: `PUT /api/v1/mobile/settings/business-hours`.
2. Mobile recent events: `GET /api/v1/mobile/recent-events`.
3. Mobile home: `GET /api/v1/mobile/home`.
4. Dashboard savings estimate.

`/api/v1/devices/*` 구현/확장은 디바이스 API 담당이므로 위 우선순위에서 제외한다.

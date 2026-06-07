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

Auth API는 mobile/dashboard가 공통으로 사용할 수 있다. 단, MVP 초기에는 모바일 매장 사용자 인증을 먼저 구현한다.

현재 단계에서는 endpoint skeleton과 Request/Response DTO만 만든다. 실제 provider 검증, JWT 발급, DB 조회/저장은 다음 단계에서 붙인다.

Auth DTO는 팀 컨벤션에 따라 `app/core/adapters/inbound/dto/auth_request.py`, `app/core/adapters/inbound/dto/auth_response.py`에 분리한다.

Auth usecase는 팀 컨벤션에 따라 행위 단위로 분리한다.

```text
app/core/application/auth/social_login_usecase.py
app/core/application/auth/join_store_usecase.py
app/core/application/auth/refresh_token_usecase.py
app/core/application/auth/logout_usecase.py
app/core/application/auth/get_current_session_usecase.py
```

현재 usecase는 실제 구현 대신 `AppException(AuthErrorCode.AUTH_NOT_IMPLEMENTED)`를 발생시킨다. Router는 FastAPI Request DTO를 받고 `Depends()` provider로 주입된 usecase를 호출하지만, application 계층은 FastAPI나 inbound DTO에 직접 의존하지 않는다.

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
- `oauth_social_provider_verifier.py`는 `SocialProviderVerifier`를 구현하고 Kakao/Naver/Google/Apple provider token 검증을 담당한다.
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
- `SocialProviderVerifier`는 provider token 검증 결과를 `SocialAccount` dataclass로 반환한다. `email`, `display_name`은 provider 정책과 동의항목 차이 때문에 nullable로 둔다.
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

- active membership 조회는 membership row만 반환하지 않고 `AuthMembershipContext`로 `AuthMembership`과 `AuthStore`를 함께 반환한다.
- `join-store` transaction method도 `AuthMembershipContext`를 반환한다.
- repository가 API response DTO를 만드는 것은 아니다. transaction 결과로 확정된 "member가 어느 store에 어떤 role로 active 연결되었는가"라는 DB context를 반환하는 것이다.
- usecase는 반환된 context로 access token을 발급하고 API response data를 조립한다.
- `social-login`의 member 조회/생성은 `find_or_create_member_by_oauth(...)` 단일 메서드로 처리한다. 같은 OAuth identity로 동시에 로그인 요청이 들어와도 중복 member가 생기지 않도록 DB unique constraint/upsert를 repository 구현에서 처리한다.
- refresh token rotate는 `rotate_refresh_token(...)` transaction 메서드 하나로 처리한다. 기존 refresh token revoke와 새 refresh token row 생성을 usecase가 두 번 호출하지 않는다.
- logout용 refresh token 폐기는 `revoke_refresh_token(...)`으로 별도 유지한다.

예상 method:

```text
AuthRepository.find_or_create_member_by_oauth(...)
AuthRepository.find_active_membership_context_by_member_id(...)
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
- refresh 시 DB에서 member status와 active membership을 다시 확인한다. inactive/blocked member 또는 inactive membership이면 refresh를 실패 처리한다.
- provider token 실제 검증은 나중에 붙이고, 지금은 verifier adapter 경계만 고려한다.
- active membership은 MVP에서 member당 1개 store만 전제로 한다.
- invite code hash는 normalize 후 HMAC-SHA256으로 계산한다.
- active membership이 없을 때 내려주는 `join_store_token`은 join-store 전용 short-lived JWT다. TTL은 10분이다.
- `join_store_token`은 별도 DB 테이블을 만들지 않고, payload에는 `token_type=join_store`, `sub`, `exp`만 둔다. `purpose`는 `token_type`과 중복되므로 넣지 않는다.
- 중요한 mutation API는 access token claim만 믿지 않고 DB에서 active membership/role을 재검증한다. 예: 설정 변경, 수동 제어, 초대코드 발급, 권한 변경.

### `POST /api/v1/auth/social-login`

소셜 provider token을 백엔드 세션으로 교환한다. 이 endpoint는 별도 signup/login 분리 없이 login-or-create로 동작한다.

해야 할 일:

- provider 값을 검증한다. MVP 후보: `kakao`, `naver`, `google`, `apple`.
- provider token을 검증한다. 실제 provider 검증 구현 전에는 verifier adapter boundary를 명확히 둔다.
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
- owner 초대코드는 매장당 active owner 1명 제약을 지킨다.
- 성공 시 app access/refresh token을 발급한다.

데이터 출처:

- `store_invitations`
- `members`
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
- member가 없거나 membership이 inactive이면 인증/권한 오류로 처리한다.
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
    "name": "A PC방"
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

Mobile API의 endpoint별 request/response shape, validation rule, projection rule, 테스트 기준은 `docs/api/mobile-api-implementation-plan.md`를 구현 기준으로 둔다. 이 문서는 API surface별 책임을 설명하고, 세부 구현 순서는 해당 문서에서 관리한다.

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
- 매장 이름, 자동제어 상태, 최신 온도/습도, freshness, 오늘 요약, 절감 추정을 조립한다.
- Home 센서는 온도와 습도만 고정 반환한다.
- 절감 추정은 실측처럼 표현하지 않고 `estimated_kwh`, `confidence`, `is_metered: false`를 함께 반환한다.
- 세부 상태값과 edge case는 `docs/api/mobile-api-implementation-plan.md`의 Home section을 따른다.

데이터 출처:

- `stores`
- `memberships`
- `aircons`
- `nodes`
- `sensor_readings`
- `device_status_logs`
- `control_policies`
- `control_decisions`
- `device_commands`
- `comfort_feedback`

### `POST /api/v1/mobile/feedback`

매장 사용자의 quick feedback을 저장한다. MVP mobile quick action은 `hot`, `cold`, `pause` 세 가지만 받는다.

해야 할 일:

- access token에서 member와 store를 확인한다.
- `type`을 검증한다. 허용값: `hot`, `cold`, `pause`.
- API 입력값은 DB 저장 시 `TOO_HOT`, `TOO_COLD`, `PAUSE_AUTOMATION`으로 매핑한다.
- DB에는 특정 에어컨, 센서값, 처리 상태를 직접 연결하지 않고 누가/어느 매장에서/어떤 피드백을/언제 눌렀는지만 저장한다.
- `hot`/`cold`는 불편 피드백으로 저장한다.
- `pause`는 자동제어 중지 요청으로 저장한다.
- MVP에서는 세 타입 모두 즉시 AC command를 발행하지 않는다.
- Recent events에 노출 가능한 user-facing event source가 되도록 저장한다.

데이터 출처:

- `comfort_feedback`
- `memberships`

### `GET /api/v1/mobile/recent-events`

매장 사용자가 이해할 수 있는 최근 조치 목록을 반환한다.

해야 할 일:

- raw table row를 그대로 반환하지 않는다.
- 자동제어 적용, 피드백 반영, 목표 온도 설정 변경 같은 user-facing event로 projection한다.
- `control_decisions`는 직접 노출하지 않는다.
- raw ACK, command id, 내부 오류 상세, Slack delivery status는 노출하지 않는다.
- 내부 MQTT 상태인 `PENDING`, `SENT`, `EXPIRED`는 앱에 노출하지 않는다.
- 더워요/추워요/자동제어 중지 요청은 "요청 접수"가 아니라 "요청 반영"으로 보여준다.
- 자동제어 적용은 어떤 설정을 넣었는지, 몇 도로 설정했는지 보여준다. 예: `자동제어가 냉방 25도로 설정`.
- 목표 온도 변경은 몇 도로 설정했는지 보여준다. 예: `목표 온도 24~27도로 설정`.
- cursor pagination 또는 limit 기반 pagination을 제공한다. MVP 기본은 `limit=20`, 최대 `50`.
- `comfort_feedback`, `device_commands`, `control_decisions` projection 세부 규칙은 `docs/api/mobile-api-implementation-plan.md`의 Recent Events section을 따른다.

데이터 출처:

- `control_decisions`
- `device_commands`
- `comfort_feedback`
- settings update event storage

### `GET /api/v1/mobile/settings`

모바일 Settings 화면에 필요한 운영 설정을 반환한다.

해야 할 일:

- 목표 온도 범위와 영업시간/휴무일을 반환한다.
- 사용자의 store membership 권한에 따라 수정 가능 여부를 함께 내려줄 수 있다.

데이터 출처:

- `control_policies`
- `stores.business_hours`
- `memberships`

### `PUT /api/v1/mobile/settings/temperature-range`

목표 온도 범위를 저장한다.

해야 할 일:

- 사용자 권한을 확인한다.
- `min_c <= max_c`를 검증한다.
- 백엔드가 정한 안전 HVAC 범위 안인지 확인한다.
- 다음 자동제어 판단부터 반영된다는 message를 반환한다.

데이터 출처:

- `control_policies`

### `PUT /api/v1/mobile/settings/business-hours`

요일별 영업시간과 휴무일을 저장한다.

해야 할 일:

- 사용자 권한을 확인한다.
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

Dashboard DTO는 팀 컨벤션에 따라 `app/core/adapters/inbound/dto/dashboard_request.py`, `app/core/adapters/inbound/dto/dashboard_response.py`에 분리한다.

Dashboard usecase는 `app/core/application/dashboard/` 아래에 둔다.

```text
app/core/application/dashboard/get_store_lists_usecase.py
app/core/application/dashboard/get_store_detail_usecase.py
app/core/application/dashboard/get_sensor_reading_logs_usecase.py
app/core/application/dashboard/get_commands_logs_usecase.py
app/core/application/dashboard/manual_control_usecase.py
app/core/application/dashboard/get_savings_estimate_usecase.py
```

`get_store_lists_usecase.py`는 DB의 `stores`, `hubs`, `nodes` 기준으로 매장 목록과 장비 online count를 반환한다. `get_store_detail_usecase.py`는 `stores`, `aircons`, `hubs`, `nodes`, store 기본 `control_policies` 기준으로 매장 상세를 반환한다. `get_sensor_reading_logs_usecase.py`는 `sensor_readings` 기준으로 매장 센서 로그를 반환한다. `get_commands_logs_usecase.py`는 `device_commands` 기준으로 매장 명령 로그를 반환한다. `manual_control_usecase.py`, `get_savings_estimate_usecase.py`는 아직 실제 구현 대신 `AppException(DashboardErrorCode.DASHBOARD_NOT_IMPLEMENTED)`를 발생시킨다. Router는 FastAPI Request DTO와 path/query parameter를 받고 `Depends()` provider로 주입된 usecase를 호출하지만, application 계층은 FastAPI나 inbound DTO에 직접 의존하지 않는다.

### Dashboard auth and data source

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
- FastAPI는 Supabase project의 JWT issuer, audience, expiry를 검증한다.
- Supabase 프로젝트가 asymmetric JWT signing key를 쓰면 `https://<project-ref>.supabase.co/auth/v1/.well-known/jwks.json`의 JWKS로 signature를 검증한다.
- Supabase 프로젝트가 HS256 shared secret signing key를 쓰면 `/auth/v1/user` 서버 검증 또는 별도 JWT secret 검증 정책을 명확히 정한 뒤 구현한다.
- FastAPI는 token claim의 `sub`와 `email`을 읽는다. `email`은 Supabase/Google에서 verified 된 값이어야 한다.
- 기존 admin row 조회는 `oauth_provider='google'`, `oauth_subject=<supabase_sub>`, `is_platform_admin=true`, `status='active'` 기준으로 한다.
- 첫 로그인 전에는 우리가 DB에 admin email row를 미리 넣는다. 이 row는 `oauth_provider='google'`, `oauth_subject='pending:<email>'`, `is_platform_admin=true`, `status='active'`를 가진다.
- 실제 Supabase Google OAuth 로그인 후 기존 subject row가 없으면 같은 email의 pending admin row를 찾고, 같은 transaction에서 `oauth_subject`를 실제 Supabase `sub`로 갱신한다.
- pending row도 없거나, `is_platform_admin=false`이거나, `status!='active'`이면 403을 반환한다.
- synthetic provider 값인 `oauth_provider='admin'`은 쓰지 않는다. OAuth provider/subject는 실제 OAuth identity 의미를 유지한다.
- 인증된 dashboard member의 `members.id`는 command mutation에서 `dashboard_ac_control_requests.member_id`와 `device_commands.member_id`에 사용한다. 현재 MVP DB에는 `created_by_email`, IP, user agent, request id 컬럼이 없으므로 이 감사 필드는 파일럿 전 DB 보강 항목으로 둔다.

참고:

- Supabase JWT: https://supabase.com/docs/guides/auth/jwts
- Supabase signing keys: https://supabase.com/docs/guides/auth/signing-keys
- Supabase Python `get_claims`: https://supabase.com/docs/reference/python/auth-getclaims

데이터 source of truth:

- Dashboard API는 현재 구현된 MVP DB schema 기준으로 구현한다.
- `runtime.sensor_reports`, `runtime.command_logs`는 디바이스 E2E 확인용이며 dashboard source of truth가 아니다.
- 대시보드용 mock 데이터가 필요하면 DB seed로 `stores`, `aircons`, `hubs`, `nodes`, `sensor_readings`, `device_commands` 등에 넣는다.
- 매장 데이터가 없으면 `GET /api/v1/dashboard/stores`는 빈 배열을 반환한다.

### `GET /api/v1/dashboard/stores`

대시보드 매장 목록을 반환한다.

해야 할 일:

- 매장 목록과 각 매장의 현재 상태 요약을 반환한다.
- 1차 구현에서는 `stores`, `hubs`, `nodes` 기준 매장 기본정보와 장비 online count를 반환한다.
- 최신 온도/습도 metric은 1차 구현 범위 밖이므로 `latest_metric = null`로 둔다.
- hub/sensor/ir node 상태 요약을 반환한다.
- 오늘 제어 횟수와 alert count는 1차 구현 범위 밖이므로 `0`으로 둔다.

데이터 출처:

- `stores`
- `hubs`
- `aircons`
- `nodes`

### `GET /api/v1/dashboard/stores/{store_id}`

대시보드 매장 상세를 반환한다.

해야 할 일:

- 매장 기본 정보, 에어컨 목록, 허브 목록, 노드 목록, 자동제어 정책 요약을 반환한다.
- 1차 구현에서는 store 기본 정책만 반환한다. 기준은 `control_policies.aircon_id is null`, `status = 'ACTIVE'`다.
- 최신 센서값은 1차 구현 범위 밖이므로 `latest_metric = null`로 둔다.
- store_id가 존재하지 않으면 404를 반환한다.

데이터 출처:

- `stores`
- `aircons`
- `hubs`
- `nodes`
- `sensor_readings`
- `device_status_logs`
- `control_policies`

### `GET /api/v1/dashboard/stores/{store_id}/readings`

매장 센서 로그를 반환한다.

해야 할 일:

- 최근 센서 수신값을 limit 기준으로 반환한다.
- 온도/습도 외 metric이 추가되어도 metric object로 확장 가능하게 둔다.
- MVP limit 기본값은 100, 최대 500으로 둔다.
- 1차 구현에서는 `sensor_readings`를 `nodes`, `aircons`와 join해서 store에 속한 `SENSOR_NODE`의 값만 반환한다.
- 정렬은 `measured_at desc, id desc` 기준이다.
- 1차 구현에서는 `limit`만 적용하고 `next_cursor = null`을 반환한다.
- store_id가 존재하지 않으면 404를 반환한다.

데이터 출처:

- `sensor_readings`
- `nodes`
- `aircons`

### `GET /api/v1/dashboard/stores/{store_id}/commands`

매장 제어 명령과 ACK 로그를 반환한다.

해야 할 일:

- 최근 명령 로그를 limit 기준으로 반환한다.
- command status, sent_at, acked_at, failure reason을 반환한다.
- MVP limit 기본값은 50, 최대 200으로 둔다.
- 1차 구현에서는 `limit`만 적용하고 `next_cursor = null`을 반환한다.
- store_id가 존재하지 않으면 404를 반환한다.

데이터 출처:

- `device_commands`
- `aircons`
- `nodes`
- `hubs`
- `control_decisions`

### `POST /api/v1/dashboard/stores/{store_id}/commands`

대시보드에서 수동 제어 명령을 발행한다.

해야 할 일:

- 요청자가 Supabase Auth + `members.is_platform_admin` 기준 내부 대시보드 권한이 있는지 확인한다.
- target node가 해당 store에 속한 IR node인지 검증한다.
- 의미 단위 AC control payload를 검증한다.
- `dashboard_ac_control_requests`에 사람이 누른 조작 요청을 기록한다.
- `device_commands`에 실제 장치로 발행할 명령과 ACK 상태를 기록한다.
- MQTT publish를 요청한다.
- ACK는 별도 polling endpoint 없이 commands 목록 재조회로 확인한다.

데이터 출처:

- `dashboard_ac_control_requests`
- `device_commands`
- `nodes`
- `hubs`
- MQTT publisher port

### `GET /api/v1/dashboard/stores/{store_id}/savings-estimate`

매장 절감 추정과 근거를 반환한다.

해야 할 일:

- `period=today`를 기본으로 지원한다.
- `estimated_kwh`, `avoided_runtime_min`, `assumed_power_kw`, `ac_count`, `confidence`, `method`, `basis`, `is_metered: false`를 반환한다.
- 실측 전력량계가 없으면 실제 전기요금 절감액처럼 표현하지 않는다.
- store_id가 존재하지 않으면 404를 반환한다.
- 현재 DB에는 전력량계 테이블이나 저장형 절감 이벤트 테이블이 없으므로 1차 구현은 계산형 read model로 시작한다.

1차 구현 범위:

- `period`는 `today`만 지원한다. 그 외 값은 400을 반환한다.
- `ac_count`는 해당 store의 `aircons.status = 'ACTIVE'` 개수다.
- `assumed_power_kw`는 절감 후보 decision에 연결된 각 `aircons.rated_kw`를 계산에 사용한다.
- `is_metered`는 항상 `false`다.
- 충분한 근거 데이터가 없으면 `estimated_kwh = null`, `avoided_runtime_min = null`, `confidence = "insufficient_data"`를 반환한다.
- 충분한 근거 데이터가 있더라도 실측값이 아니므로 `confidence`는 최대 `"low"`로 제한한다.

절감 추정 입력 후보:

- `aircons.rated_kw`: 에어컨 정격 전력 가정값이다. 없으면 kWh 계산을 하지 않는다.
- `control_decisions`: 자동제어 판단 이력이다. `decided_action`, `command_issued`, `cycle_at`, `reasoning`을 본다.
- `device_commands`: 실제 명령 발행 및 ACK 상태 확인용이다. `decision_id`로 자동 판단과 연결한다.

1차 계산 정책:

- 자동제어 판단 중 `command_issued = true`인 row만 절감 후보로 본다.
- `device_commands.status = 'ACKED'`인 명령만 실제 적용된 절감 후보로 본다.
- `decided_action = 'COOL_OFF'`는 냉방 off로 인한 런타임 회피 후보로 본다.
- `decided_action = 'ADJUST_TEMP'`는 목표온도 상향인 경우만 절감 후보로 본다. 현재 schema만으로 상향 여부를 엄밀히 알기 어려우면 1차 구현에서는 제외한다.
- `decided_action = 'MAINTAIN'`, `COOL_ON`은 절감 후보에서 제외한다.
- `avoided_runtime_min`은 savings API가 임의로 계산하지 않는다. 자동제어 로직이 판단 시점에 `control_decisions.reasoning.avoided_runtime_min`으로 저장해야 한다.
- `control_decisions.reasoning.avoided_runtime_min` 값이 없으면 `avoided_runtime_min = null`, `estimated_kwh = null`, `confidence = "insufficient_data"`를 반환한다.
- `estimated_kwh`는 절감 후보 decision별로 `avoided_runtime_min / 60 * aircon.rated_kw`를 계산한 뒤 합산한다.

자동제어 로직 책임:

- 자동제어 로직은 `control_decisions` row를 만들 때 절감 시간 추정이 가능한 결정에만 `reasoning.avoided_runtime_min`을 넣는다.
- `reasoning.avoided_runtime_min`은 숫자 minute 단위다.
- 자동제어 로직이 절감 시간을 판단할 근거가 없으면 이 값을 넣지 않는다.
- savings API는 이 값을 신뢰 가능한 실측값으로 보지 않고, 추정 계산의 입력값으로만 사용한다.

응답 의미:

- `estimated_kwh`: 전력량계 실측이 아닌 추정 전력량이다.
- `avoided_runtime_min`: 자동제어로 회피했다고 볼 수 있는 냉방 운전 시간 추정치다.
- `assumed_power_kw`: 계산에 사용한 정격 전력 가정값이다.
- `ac_count`: 계산 대상 active aircon 개수다.
- `confidence`: `"insufficient_data"` 또는 `"low"`를 사용한다.
- `method`: 1차 구현에서는 `"control_decision_reasoning_based"`를 사용한다.
- `basis`: 사용자/운영자가 수치 근거를 이해할 수 있는 짧은 설명이다.
- `is_metered`: 실측 전력량계 기반 여부다. 1차 구현에서는 항상 `false`다.

확정이 필요한 질문:

- `assumed_power_kw`를 active aircon `rated_kw`의 합으로 볼지, 평균으로 볼지 정해야 한다. 매장 전체 절감량이면 합이 더 자연스럽고, 단일 명령 기준이면 해당 aircon의 `rated_kw`가 더 정확하다.
- `control_decisions.reasoning`에 `avoided_runtime_min`을 저장하도록 자동제어 쪽 계약을 같이 둘지 정해야 한다. 없으면 savings API는 대부분 `insufficient_data`가 된다.
- `period`를 1차에서 `today`만 받을지, `yesterday`, `last_7_days`까지 문서상 먼저 열어둘지 정해야 한다.
- `device_commands.status` 기준을 `SENT` 이상으로 볼지, `ACKED`만 볼지 정해야 한다. 엄격한 절감 추정이면 `ACKED`만 보는 편이 낫다.

데이터 출처:

- `stores`
- `aircons`
- `control_decisions`
- `device_commands`

## `/api/v1/devices/*`

역할: 허브/디바이스 통신 확인, 명령 테스트, MQTT/Postgres E2E 확인을 담당한다.

담당: 은수.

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

`/api/v1/devices/*` 구현/확장은 은수 담당이므로 위 우선순위에서 제외한다.

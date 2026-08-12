# Auth API Task Plan

작성일: 2026-06-07
상태: Auth backend 구현 태스크 기준 문서

## 목적

이 문서는 `/api/v1/auth/*` 구현 태스크가 해야 할 일과 완료 기준을 정한다.

Auth는 모바일 앱의 소셜 로그인, 매장 초대코드 연결, access/refresh token 생명주기, 현재 세션 확인을 담당한다. 구현자는 `/goal`에서 이 문서를 기준으로 TDD 순서로 진행한다.

이 문서는 모바일 매장 사용자 Auth 구현 기준이다. Dashboard admin auth는 Supabase Auth + Google OAuth + platform admin 검증을 사용하는 별도 흐름이며, `docs/api/dashboard-api-implementation-plan.md`의 Dashboard Auth section을 따른다. 모바일 Auth 구현자는 dashboard admin verifier를 임의로 만들지 않는다.

## 태스크 경계

Auth 태스크에서 할 수 있는 일:

- `app/core/adapters/inbound/auth_router.py`
- `app/core/adapters/inbound/dto/auth_request.py`
- `app/core/adapters/inbound/dto/auth_response.py`
- `app/core/application/auth/`
- `app/core/ports/auth_repository.py`
- `app/core/ports/auth_token.py`
- `app/core/ports/social_auth.py`
- `app/core/adapters/outbound/jwt_auth_token_service.py`
- `app/core/adapters/outbound/oauth_social_provider_verifier.py`
- `app/core/adapters/outbound/postgres_auth_repository.py`
- Auth 관련 FastAPI dependency
- Auth 관련 container wiring
- Auth endpoint/usecase 테스트
- Auth API 문서

Auth 태스크에서 침범하지 않는 일:

- `/api/v1/mobile/*` endpoint 구현
- `/api/v1/dashboard/*` endpoint 구현
- dashboard store 생성/초대코드 발급 API 구현
- mobile/dashboard response projection 구현
- device/MQTT protocol 구현
- 자동제어 알고리즘 구현
- 다른 태스크가 맡은 migration 임의 추가
- Auth 구현만을 위해 mobile/dashboard/device 파일에 임시 mock 비즈니스 로직 추가

다른 태스크 산출물이 아직 없으면 Auth 태스크는 그 영역을 만들지 않는다. 필요한 dependency가 없으면 다음 중 하나로 처리한다.

1. 이미 합의된 port/interface가 있으면 그 interface까지만 사용한다.
2. interface도 없으면 문서와 테스트에 dependency를 명시하고 해당 구현은 대기한다.
3. 임시로 mobile/dashboard/device 구현을 만들지 않는다.

예:

- Dashboard 초대코드 발급 API가 아직 없으면 Auth는 발급 API를 만들지 않는다. Auth는 이미 DB에 존재하는 `store_invitations`를 검증/사용하는 `join-store`만 구현한다.
- Mobile Home API가 아직 없으면 Auth는 Home 진입용 response를 만들지 않는다. Auth는 token/session 결과만 반환한다.
- Dashboard admin auth는 dashboard/security 태스크 범위다. 모바일 Auth 구현자가 Supabase dashboard verifier를 임의로 만들지 않는다.
- Device/MQTT 태스크가 없으면 Auth는 command publisher나 ACK 처리 계약을 만들지 않는다.

## 고정 전제

- 모든 Auth endpoint는 `/api/v1/auth/*` 아래에 둔다.
- 모든 성공 응답은 `{"status": 200, "data": ..., "message": null}` envelope을 사용한다.
- MVP Auth에는 별도 `/auth/signup`, `/auth/login` endpoint를 두지 않는다.
- `POST /api/v1/auth/social-login` 하나가 OAuth identity 기준 login-or-create를 처리한다.
- active membership은 MVP에서 member당 1개 store만 전제로 한다.
- Auth usecase와 port는 현재 레포 스타일에 맞춰 sync로 시작한다.
- Port model은 API request/response DTO가 아니다.
- HTTP DTO는 `app/core/adapters/inbound/dto/`에 두고, port model은 `app/core/ports/*.py`에 둔다.
- AuthRepository port model은 `dataclass(frozen=True)`를 사용한다.
- 내부 ID 타입은 `uuid.UUID`를 사용하고, HTTP DTO에서는 string으로 직렬화한다.
- enum 성격 값은 `Literal[...]`로 좁힌다.

Literal 기준:

```python
OAuthProvider = Literal["kakao", "google", "apple"]
StoreRole = Literal["owner", "manager", "staff", "viewer"]
MemberStatus = Literal["active", "suspended"]
MembershipStatus = Literal["active", "archived"]
StoreStatus = Literal["ACTIVE", "INACTIVE", "ONBOARDING", "ARCHIVED"]
```

`members.status`는 `active/suspended`만 사용한다. 탈퇴는 status 값이 아니라 `members.withdrawn_at is not null`로 판단한다.
`memberships.status`는 `active/archived`를 사용한다.
`stores.status`는 `ACTIVE/INACTIVE/ONBOARDING/ARCHIVED`를 사용한다. Auth app session은 `stores.status == "ACTIVE"`일 때만 허용한다.

## Token 정책

JWT payload:

- 모든 JWT payload에는 `token_type`을 넣는다.
- member 식별자는 표준 claim인 `sub`를 사용한다.
- 만료는 표준 claim인 `exp`를 사용한다.
- Python claims dataclass에서는 `sub`를 `member_id`, `exp`를 `expires_at`으로 변환한다.
- `join_store_token`에 `purpose`는 넣지 않는다. `token_type=join_store`와 중복되기 때문이다.

Payload shape:

```json
{
  "token_type": "access",
  "sub": "member_uuid",
  "store_id": "store_uuid",
  "store_role": "owner",
  "exp": 1234567890
}
```

```json
{
  "token_type": "refresh",
  "jti": "refresh_token_uuid",
  "sub": "member_uuid",
  "exp": 1234567890
}
```

```json
{
  "token_type": "join_store",
  "sub": "member_uuid",
  "exp": 1234567890
}
```

TTL:

```text
access token      15분
refresh token     60일
join_store_token  10분
```

보안 기준:

- access token claim은 빠른 context hint다.
- 최종 권한 근거는 DB 재검증이다.
- `auth/me`와 refresh는 DB에서 `members.status`, `members.withdrawn_at`, active membership을 다시 확인한다.
- `auth/me`, refresh, active membership context 기반 access token 발급은 `stores.status == "ACTIVE"`일 때만 성공한다.
- 설정 변경, 수동 제어, 초대코드 발급, 권한 변경 같은 중요한 mutation은 DB에서 active membership/role을 재검증한다.

## Port와 구현체

Port:

```text
app/core/ports/auth_repository.py
app/core/ports/auth_token.py
app/core/ports/social_auth.py
```

구현체:

```text
app/core/adapters/outbound/jwt_auth_token_service.py
app/core/adapters/outbound/oauth_social_provider_verifier.py
app/core/adapters/outbound/postgres_auth_repository.py
```

Class:

```python
class AuthRepository(Protocol): ...
class PostgresAuthRepository(AuthRepository): ...

class TokenIssuer(Protocol): ...
class TokenVerifier(Protocol): ...
class JwtAuthTokenService(TokenIssuer, TokenVerifier): ...

class SocialProviderVerifier(Protocol): ...
class OAuthSocialProviderVerifier(SocialProviderVerifier): ...
```

`postgres_auth_repository.py`는 DB 통신용 구현체다. `jwt_auth_token_service.py`는 DB 통신을 하지 않고 JWT 발급/검증만 담당한다. `oauth_social_provider_verifier.py`는 외부 OAuth provider credential 검증을 담당한다.

## 공통 완료 기준

모든 태스크는 아래 순서를 지킨다.

1. 기능 분석
2. edge/basic test 작성
3. RED 확인
4. 구현
5. GREEN 검증

공통 테스트 기준:

- usecase 단위 테스트는 fake repository/fake verifier/fake token service로 검증한다.
- router 테스트는 FastAPI dependency override로 검증한다.
- 성공 응답은 `{"status": 200, "data": ..., "message": null}` envelope을 검증한다.
- usecase는 FastAPI Request/Response DTO를 직접 import하지 않는다.
- port 구현체 테스트는 port contract 기준으로 검증한다.
- Auth task는 mobile/dashboard/device endpoint를 새로 만들지 않는다.

검증 명령:

```bash
PYTHONPATH=. uv run --with pytest --with httpx2 python -m pytest -q
uv run python -m compileall -q app migrations scripts
```

## Task 1. Auth Port Contracts

목표:

- Auth usecase가 의존할 port와 내부 dataclass model을 만든다.

Scope:

- `auth_token.py`: `AccessTokenClaims`, `RefreshTokenClaims`, `JoinStoreTokenClaims`, `TokenIssuer`, `TokenVerifier`
- `social_auth.py`: `SocialAccount`, `SocialProviderVerifier`
- `auth_repository.py`: `AuthMember`, `AuthStore`, `AuthMembership`, `AuthMembershipContext`, `AuthInvitation`, `AuthRefreshToken`, `AuthRepository`
- `AuthRepository`의 dataclass는 같은 파일 안에 둔다.

확정된 member port model:

```python
@dataclass(frozen=True)
class AuthMember:
    id: UUID
    email: str | None
    name: str | None
    oauth_provider: OAuthProvider
    status: MemberStatus
    withdrawn_at: datetime | None
```

`AuthMember`의 `name`은 DB `members.name`을 그대로 반영한 내부 필드다. API response의 `display_name`은 usecase/router DTO 조립 시 `name`에서 매핑한다. `oauth_subject`는 login identity 조회 조건으로만 쓰고, API 응답이나 auth session 판단에 필요하지 않으므로 port model에는 넣지 않는다.

확정된 store port model:

```python
@dataclass(frozen=True)
class AuthStore:
    id: UUID
    name: str
    address: str
    status: StoreStatus
```

`AuthStore.address`는 DB `stores.address`가 필수 컬럼이므로 nullable로 두지 않는다. `region`은 auth 판단과 auth response에 쓰지 않으므로 port model에는 넣지 않는다.

확정된 membership port model:

```python
@dataclass(frozen=True)
class AuthMembership:
    id: UUID
    member_id: UUID
    store_id: UUID
    store_role: StoreRole
    status: MembershipStatus
```

`AuthMembership`에는 auth 판단에 필요한 필드만 둔다. `created_at`, `updated_at` 같은 감사 필드는 Auth usecase 판단에 쓰지 않으므로 포함하지 않는다.

확정된 membership context port model:

```python
@dataclass(frozen=True)
class AuthMembershipContext:
    member: AuthMember
    store: AuthStore
    membership: AuthMembership
```

`AuthMembershipContext`는 DB join 결과를 usecase가 바로 판단할 수 있게 묶은 내부 context다. API response DTO가 아니며, usecase/router DTO 조립 시 필요한 값만 response shape으로 매핑한다.

확정된 invitation port model:

```python
@dataclass(frozen=True)
class AuthInvitation:
    id: UUID
    store_id: UUID
    invite_role: StoreRole
    expires_at: datetime
    revoked_at: datetime | None
    used_at: datetime | None
```

`store_invitations`에는 status 컬럼이 없으므로 invitation port model에도 status field를 만들지 않는다. 유효 상태는 `revoked_at is null`, `used_at is null`, `expires_at >= now`로 판단한다. `code_hash`는 DB 조회 조건이고, `created_by_member_id`, `created_at`은 감사 필드이므로 port model에는 넣지 않는다.

확정된 refresh token port model:

```python
@dataclass(frozen=True)
class AuthRefreshToken:
    id: UUID
    member_id: UUID
    expires_at: datetime
    revoked_at: datetime | None
```

`AuthRefreshToken.id`는 refresh JWT payload의 `jti`와 같은 값이다. `created_at`은 감사 필드이므로 port model에는 넣지 않는다.

완료 기준:

- port 파일은 외부 기술 구현체를 import하지 않는다.
- claim/model dataclass는 `frozen=True`다.
- ID는 `UUID`다.
- status/role/provider는 확정된 `Literal[...]`을 사용한다.
- `TokenVerifier` 반환 타입은 dict가 아니라 claim dataclass다.
- `SocialProviderVerifier` 반환 타입은 `SocialAccount`이고 `email`, `display_name`은 nullable이다.

Dependency:

- DB migration이나 실제 SQL 구현을 이 태스크에서 만들지 않는다.
- OAuth provider 실제 연동을 이 태스크에서 만들지 않는다.

## Task 2. JWT Auth Token Service

목표:

- `TokenIssuer`와 `TokenVerifier`를 JWT로 구현한다.

Scope:

- `JwtAuthTokenService`
- access/refresh/join_store token 발급
- access/refresh/join_store token 검증
- `token_type` 검증
- `sub` to `member_id`, `exp` to `expires_at` 변환

완료 기준:

- access token payload에 `token_type=access`, `sub`, `store_id`, `store_role`, `exp`가 들어간다.
- refresh token payload에 `token_type=refresh`, `jti`, `sub`, `exp`가 들어간다.
- join_store token payload에 `token_type=join_store`, `sub`, `exp`가 들어간다.
- 잘못된 `token_type`은 각 verifier에서 실패한다.
- 만료된 token은 실패한다.
- `purpose` field는 만들지 않는다.
- DB 조회를 하지 않는다.

Settings:

- `app/common/config.py`의 `Settings`에 JWT/초대코드 hash 설정을 추가한다.
- env 이름은 기존 `TEMPIO_` prefix가 붙는다.

```python
jwt_secret_key: str
jwt_algorithm: str = "HS256"
access_token_ttl_minutes: int = 15
refresh_token_ttl_days: int = 60
join_store_token_ttl_minutes: int = 10
invite_code_hash_secret: str
```

`jwt_secret_key`는 JWT 서명 전용이다. `invite_code_hash_secret`은 초대코드 HMAC-SHA256 hash 전용으로 분리한다. 둘 중 하나가 비어 있으면 실제 Auth 구현은 설정 오류로 실패해야 한다.

Dependency:

- provider 검증이나 DB repository 구현을 이 태스크에서 만들지 않는다.

## Task 3. OAuth Social Provider Verifier

목표:

- provider credential을 검증하고 내부 `SocialAccount`로 변환하는 경계를 만든다.

Scope:

- `OAuthSocialProviderVerifier`
- provider 값 검증
- Google/Apple/Kakao provider별 verifier method boundary
- 실제 provider 응답을 `SocialAccount`로 normalize

완료 기준:

- verifier는 `SocialAccount(provider, oauth_subject, email, display_name)`을 반환한다.
- `email`, `display_name`이 없어도 실패하지 않는다.
- provider credential 실패는 auth error로 변환 가능한 예외를 낸다.
- 실제 provider API 연동이 준비되지 않았으면 skeleton은 명시적으로 not implemented error를 낸다.

Dependency:

- provider별 client id/secret/env가 확정되지 않았으면 실제 외부 API 호출 구현은 대기한다.
- social-login usecase는 verifier port만 사용한다.

## Task 4. Postgres Auth Repository

목표:

- `AuthRepository` port를 Postgres DB 쿼리로 구현한다.

Scope:

- `PostgresAuthRepository`
- `find_or_create_member_by_oauth(...)`
- `find_active_membership_context_by_member_id(...)`
- `find_active_membership_context_by_member_id_and_store_id(...)`
- `use_invitation_to_create_membership(...)`
- `create_refresh_token(...)`
- `find_refresh_token(...)`
- `rotate_refresh_token(...)`
- `revoke_refresh_token(...)`

완료 기준:

- `find_or_create_member_by_oauth(...)`는 DB unique constraint/upsert로 중복 member 생성을 막는다.
- active membership 조회는 `AuthMembershipContext`를 반환한다.
- MVP에서는 active membership을 member당 1개 store로 DB partial unique와 join-store transaction 조건에서 제한한다.
- `/auth/me`처럼 access token에 `store_id`가 들어있는 경로는 `member_id + store_id`로 context를 다시 조회한다.
- `AuthMembershipContext.store.status`가 ACTIVE가 아니면 app session 발급 경로에서 실패 처리할 수 있어야 한다.
- `use_invitation_to_create_membership(...)`는 transaction으로 초대코드 검증, membership 생성, 초대코드 사용 처리를 묶는다.
- invitation 유효성은 `revoked_at`, `used_at`, `expires_at`로 판단한다. 별도 status 컬럼을 가정하지 않는다.
- owner 초대코드는 기존 active owner가 있어도 사용할 수 있으며, 새 사용자를 추가 owner로 만든다.
- `rotate_refresh_token(...)`는 transaction으로 기존 token revoke와 새 token insert를 묶는다.
- `revoke_refresh_token(...)`은 logout용으로 유지한다.

Dependency:

- `store_invitations` 발급 API는 dashboard task 범위다. Auth task는 발급 API를 만들지 않는다.
- 필요한 DB table/column이 migration에 없으면 Auth-owned schema인지 확인한다. 다른 task 소유 migration이면 임의 생성하지 않고 대기한다.

## Task 5. Bearer Session Dependency

목표:

- FastAPI dependency가 Authorization header에서 bearer token 문자열을 추출하고, auth usecase가 검증된 current session을 반환한다.

Scope:

- `get_bearer_token(...)`
- `GetCurrentSessionUsecase`
- `CurrentSession` 내부 dataclass 또는 port model
- mobile/dashboard가 사용할 session contract 문서화

완료 기준:

- dependency는 header parsing만 담당한다.
- token 검증은 usecase에서 `TokenVerifier`로 수행한다.
- `auth/me`는 DB에서 member/membership/store context를 다시 확인한다.
- membership이 archived이거나 member가 suspended 또는 withdrawn 상태이면 실패한다.
- store status가 ACTIVE 또는 ONBOARDING이 아니면 실패한다.

Dependency:

- Mobile task는 `CurrentSession(member_id, store_id, store_role)`만 사용한다.
- CurrentSession이 없으면 mobile task는 auth 구현을 직접 만들지 않고 대기한다.

## Task 6. Social Login Usecase

Endpoint:

```text
POST /api/v1/auth/social-login
```

목표:

- provider credential을 검증하고, OAuth identity 기준으로 member를 확보한 뒤 app session 또는 join-store flow로 분기한다.

Scope:

- `SocialLoginUsecase`
- `OAuthSocialProviderVerifier`
- `AuthRepository.find_or_create_member_by_oauth(...)`
- `AuthRepository.find_active_membership_context_by_member_id(...)`
- `TokenIssuer.issue_access_token(...)`
- `TokenIssuer.issue_refresh_token(...)`
- `TokenIssuer.issue_join_store_token(...)`
- `AuthRepository.create_refresh_token(...)`

완료 기준:

- active membership이 있고 store status가 ACTIVE 또는 ONBOARDING이면 access/refresh token을 반환한다.
- active membership이 없으면 access/refresh token을 반환하지 않고 `join_store_token`, `requires_store_invite=true`, `membership_status=none`을 반환한다.
- active membership이 있어도 store status가 ACTIVE 또는 ONBOARDING이 아니면 app session 발급은 실패한다.
- `join_store_token` TTL은 10분이다.
- OAuth identity 동시 요청에서도 member 중복 생성이 발생하지 않는다.
- 별도 signup/login endpoint를 만들지 않는다.

Dependency:

- provider 실제 검증 adapter가 준비되지 않았으면 verifier skeleton에 맞춰 usecase test를 fake verifier로 진행한다.

## Task 7. Join Store Usecase

Endpoint:

```text
POST /api/v1/auth/join-store
```

목표:

- 소셜 인증은 되었지만 active membership이 없는 member를 초대코드로 store membership에 연결한다.

Scope:

- `JoinStoreUsecase`
- `TokenVerifier.verify_join_store_token(...)`
- invite code normalize
- HMAC-SHA256 code hash
- `AuthRepository.use_invitation_to_create_membership(...)`
- access/refresh token 발급
- refresh token row 생성

완료 기준:

- `join_store_token`이 access/refresh token이면 실패한다.
- 만료된 `join_store_token`은 실패한다.
- invalid/revoked/expired/overused invite code는 실패한다.
- invitation 대상 store status가 ACTIVE 또는 ONBOARDING이 아니면 실패한다.
- 성공 시 membership이 생성되고 invitation 사용 처리가 같은 transaction으로 완료된다.
- 성공 시 access/refresh token을 반환한다.

Dependency:

- 초대코드 발급 API가 없으면 만들지 않는다.
- dashboard task가 invitation 발급 UI/API를 만들 때까지 Auth는 DB에 존재하는 invitation 검증만 담당한다.

## Task 8. Refresh Token Usecase

Endpoint:

```text
POST /api/v1/auth/refresh
```

목표:

- refresh token으로 새 access/refresh token pair를 발급하고 refresh token을 rotate한다.

Scope:

- `RefreshTokenUsecase`
- `TokenVerifier.verify_refresh_token(...)`
- `AuthRepository.find_refresh_token(...)`
- `AuthRepository.find_active_membership_context_by_member_id(...)`
- `AuthRepository.rotate_refresh_token(...)`
- `TokenIssuer.issue_access_token(...)`
- `TokenIssuer.issue_refresh_token(...)`

완료 기준:

- revoked/expired/unknown refresh token은 실패한다.
- refresh token `jti`와 DB `refresh_tokens.id`가 일치해야 한다.
- token `sub`와 DB `refresh_tokens.member_id`가 일치해야 한다.
- member suspended/withdrawn, membership archived, store non-ACTIVE이면 실패한다.
- 성공 시 기존 refresh token은 revoke되고 새 row가 생성된다.
- 새 access token에는 최신 active membership context가 들어간다.

Dependency:

- active membership context 조회가 없으면 구현하지 않고 AuthRepository task 완료를 기다린다.

## Task 9. Logout Usecase

Endpoint:

```text
POST /api/v1/auth/logout
```

목표:

- refresh token을 revoke한다.

Scope:

- `LogoutUsecase`
- `TokenVerifier.verify_refresh_token(...)`
- `AuthRepository.revoke_refresh_token(...)`

완료 기준:

- 정상 refresh token은 revoked 처리된다.
- 이미 revoked 된 token도 idempotent하게 성공 처리한다.
- invalid/expired refresh token은 인증 오류로 실패한다.
- 클라이언트는 서버 실패와 무관하게 local secure storage를 비운다는 문서를 유지한다.

Dependency:

- 모바일 앱 storage 구현은 mobile-app task 범위다. Auth task는 앱 storage 코드를 만들지 않는다.

## Task 10. Current Session Usecase

Endpoint:

```text
GET /api/v1/auth/me
```

목표:

- access token 기준으로 현재 member와 active store membership context를 확인한다.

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

완료 기준:

- access token `token_type=access`만 허용한다.
- token claim만 반환하지 않고 DB에서 member/membership/store를 다시 확인한다.
- suspended/withdrawn member는 실패한다.
- store status가 ACTIVE 또는 ONBOARDING이 아니면 실패한다.
- active membership이 없으면 실패한다.
- 응답은 `member`, `store`, `membership` nested object를 유지한다.

Dependency:

- mobile Home/dashboard API를 호출하지 않는다.
- mobile/dashboard는 이 endpoint나 `CurrentSession` dependency를 사용하고, 자체 JWT verifier를 만들지 않는다.

## Task 11. Wiring And Regression

목표:

- Auth port 구현체와 usecase를 composition root에 연결한다.

Scope:

- `app/common/container.py`
- `app/common/dependencies.py`
- `app/main.py`
- Auth error code/handler
- route registration

Auth error code matrix:

| Code | HTTP | 사용 위치 |
|------|------|-----------|
| `AUTH_NOT_IMPLEMENTED` | 501 | skeleton이 아직 실제 구현으로 교체되지 않은 endpoint |
| `AUTH_TOKEN_MISSING` | 401 | Authorization header 또는 required token 누락 |
| `AUTH_TOKEN_INVALID` | 401 | JWT 서명/형식/`token_type`/`sub`/`jti` 불일치 |
| `AUTH_TOKEN_EXPIRED` | 401 | access/refresh/join_store token 만료 |
| `AUTH_PROVIDER_UNSUPPORTED` | 400 | 지원하지 않는 OAuth provider |
| `PROVIDER_CREDENTIAL_INVALID` | 401 | provider credential 검증 실패 |
| `MEMBER_NOT_ALLOWED` | 403 | member suspended 또는 withdrawn |
| `AUTH_MEMBERSHIP_NOT_FOUND` | 403 | active membership 없음 |
| `STORE_NOT_ACTIVE` | 403 | store status가 ACTIVE 또는 ONBOARDING이 아님 |
| `INVITE_INVALID` | 400 | 초대코드 hash 매칭 실패 또는 형식 오류 |
| `INVITE_EXPIRED` | 400 | 초대코드 만료 |
| `INVITE_REVOKED` | 400 | 초대코드 revoked |
| `INVITE_ALREADY_USED` | 409 | 이미 사용된 초대코드 |
| `AUTH_REFRESH_TOKEN_REVOKED` | 401 | refresh에서 revoked token 사용 |
| `AUTH_CONFIG_NOT_READY` | 500 | JWT secret 또는 invite hash secret 미설정 |

⚠️ **2026-08-06 에 이 표가 바뀌었다** — 위 이름들은 응답 `code` 값 그 자체다. 초대 4종은
`AuthErrorCode` 에서 `MembershipErrorCode` 로 옮기며 `AUTH_` 접두를 걷었고
(`INVITE_*`), `MEMBER_NOT_ALLOWED`·`STORE_NOT_ACTIVE` 는 `AuthErrorCode` 에 남되 접두만
걷었다. 던지는 자리 0이던 `AUTH_MEMBER_ALREADY_HAS_STORE`(409) 는 카탈로그에서 걷혀
이 표에서도 빠졌다 — 같은 유니크 위반은 이제 `MEMBERSHIP_CONFLICT`(409) 로 나가고,
같은 매장 재합류는 애초에 충돌이 아니라 재활성(200)이 됐다. 정본은
`app/common/error/errorcode/{auth,membership}_error_code.py` 다.

완료 기준:

- `app/main.py`는 object graph를 직접 흩뿌리지 않고 container를 사용한다.
- router는 `app.state`에 직접 접근하지 않는다.
- `POST /api/v1/auth/social-login`, `POST /api/v1/auth/join-store`, `POST /api/v1/auth/refresh`, `POST /api/v1/auth/logout`, `GET /api/v1/auth/me`가 등록된다.
- auth skeleton 501은 실제 구현된 endpoint에서 제거된다.
- 전체 compile과 auth tests가 통과한다.

Dependency:

- mobile/dashboard route 구현을 이 태스크에서 수정하지 않는다.
- shared container 변경이 mobile/dashboard 작업과 충돌하면 먼저 현재 branch 상태를 확인하고, 해당 태스크 변경을 되돌리지 않는다.

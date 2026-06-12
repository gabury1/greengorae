# OAuth Provider Implementation Plan

작성일: 2026-06-10
최근 갱신: 2026-06-12
상태: OAuth provider verifier 구현 반영 중

## 결론

백엔드는 `/api/v1/auth/social-login`의 세션 발급 배관과 mobile-app 최신 계약의 request shape을 가지고 있다. 현재 구현은 `OAuthSocialProviderVerifier`에서 Google/Apple/Kakao provider credential을 실제 provider 서버 또는 provider 공개키로 검증한다.

구현 목표는 다음이다.

1. mobile-app이 보내는 `{ provider, credential_type, credential, raw_nonce, provider_client_id }` 요청을 받는다.
2. provider별 credential을 검증해 `SocialAccount(provider, oauth_subject, email, display_name)`으로 정규화한다.
3. 기존 `SocialLoginUsecase`가 이 `SocialAccount`로 member를 생성/조회하고, active membership 여부에 따라 app token 또는 `join_store_token`을 발급한다.
4. provider credential, authorization code, access token, id token, raw nonce, app token 원문은 저장하거나 로그에 남기지 않는다.

## 현재 확정 범위

### Mobile-app 준비 상태

mobile-app은 Google, Apple, Kakao 로그인 credential을 백엔드로 보낼 준비가 끝난 상태로 본다.

| Provider | Mobile credential | BE로 보내는 값 |
| --- | --- | --- |
| Google | ID token | `provider=google`, `credential_type=id_token`, `credential=<idToken>` |
| Apple | authorization code + raw nonce | `provider=apple`, `credential_type=authorization_code`, `credential=<authorizationCode>`, `raw_nonce=<rawNonce>` |
| Kakao | access token | `provider=kakao`, `credential_type=access_token`, `credential=<accessToken>` |

모바일/콘솔 결정:

- Google은 mobile SDK의 `authenticate()` 결과 ID token을 사용한다. BE redirect URL은 만들지 않는다.
- Apple은 iOS only provider로 지원한다. Android active provider는 Google/Kakao만 둔다.
- Kakao는 Kakao Developers native app key, Android package/key hash, iOS bundle id, Kakao Login 활성화 기준으로 등록한다.
- 별도 web 로그인 제품은 구현하지 않는다.

### Backend 개발 원칙

BE 구현은 TDD로 진행한다. 각 phase는 먼저 실패하는 테스트를 만들고, 그 테스트를 통과시키는 최소 구현을 넣은 뒤 관련 테스트를 다시 돌린다.

우선순위:

1. request contract 정렬: `{ provider, provider_token }`에서 `{ provider, credential_type, credential, raw_nonce }`로 변경한다.
2. verifier port 정렬: `verify(provider, provider_token)` 대신 `verify(SocialCredential)`을 사용한다.
3. provider skeleton: credential type 조합, 빈 credential, Apple raw nonce 누락을 외부 API 호출 전에 거부한다.
4. Google 검증: 앱이 보낸 id token 검증.
5. Apple 검증: iOS client id 기준 client secret JWT 생성, authorization code 교환, id token/JWKS/nonce 검증.
6. Kakao 검증: access token으로 Kakao token info 또는 userinfo를 호출해 Kakao user id를 검증한다.
7. 기존 session 발급 배관과 합쳐 active membership/token 발급 smoke를 확인한다.

## 기준 문서와 현재 구현

### Backend 기준

- `docs/api/auth-api-task-plan.md`
  - `/api/v1/auth/*` 구현 태스크 기준 문서.
  - `OAuthSocialProviderVerifier`가 외부 provider 검증을 담당한다고 정의한다.
- `docs/api/backend-api-responsibilities.md`
  - Auth API 책임과 port/adapters 경계를 정의한다.
  - OAuth provider credential 검증, Auth usecase, router/application 경계를 정의한다.
- `docs/api/mobile-app-api-contract-data-list.md`
  - mobile-app 계약 입력 동기화 문서다.
  - `provider`, `credential_type`, `credential`, optional `raw_nonce` 계약을 백엔드 기준으로도 유지한다.

### Mobile-app 기준

- `../mobile-app/docs/api-contract.md`
  - `POST /api/v1/auth/social-login` 요청 shape은 `provider`, `credential_type`, `credential`, optional `raw_nonce`.
- `../mobile-app/docs/openapi.yaml`
  - `SocialLoginRequest.required = [provider, credential_type, credential]`.
- `../mobile-app/docs/social-login-implementation.md`
  - Google/Apple/Kakao provider별 credential strategy와 backend 검증 책임을 정의한다.
- `../mobile-app/lib/features/auth/models/auth_models.dart`
  - 실제 앱 요청 모델도 `credential_type`, `credential`, `raw_nonce`를 보낸다.

### Backend 현재 코드

이미 구현된 것:

- `app/core/adapters/inbound/auth_router.py`
  - `POST /api/v1/auth/social-login` 라우터 등록.
- `app/core/application/auth/social_login_usecase.py`
  - provider 검증 결과로 member 생성/조회.
  - active membership이면 access/refresh token 발급.
  - active membership이 없으면 `join_store_token` 발급.
- `app/core/adapters/outbound/postgres_auth_repository.py`
  - `(oauth_provider, oauth_subject)` 기준 member upsert.
  - active membership context 조회.
  - refresh token row 생성/회전.
- `app/core/adapters/outbound/jwt_auth_token_service.py`
  - app access/refresh/join_store token 발급과 검증.

현재 반영된 것:

- `app/core/adapters/inbound/dto/auth_request.py`
  - `SocialLoginRequest`는 `{ provider, credential_type, credential, raw_nonce, provider_client_id }`를 받는다.
- `app/core/ports/social_auth.py`
  - `SocialProviderVerifier.verify(SocialCredential)` 형태로 provider credential type을 전달한다.
- `app/core/adapters/outbound/oauth_social_provider_verifier.py`
  - Google id token 검증, Apple authorization code/JWKS/nonce 검증, Kakao access token 검증을 담당한다.
- `app/common/config.py`
  - provider별 OAuth 검증 설정을 가진다.
- `app/common/container.py`
  - `Settings`를 주입해 `OAuthSocialProviderVerifier(settings=settings)`를 생성한다.
- `pyproject.toml`
  - provider API 호출과 ID token/JWKS 검증에 필요한 runtime dependency를 포함한다.

## Request Contract

`POST /api/v1/auth/social-login`

```json
{
  "provider": "google",
  "credential_type": "id_token",
  "credential": "<Google ID token>",
  "raw_nonce": null
}
```

필드 의미:

| 필드 | 의미 |
| --- | --- |
| `provider` | 소셜 로그인 제공자. `google`, `apple`, `kakao` |
| `credential_type` | 앱이 provider SDK에서 받은 credential 종류. `authorization_code`, `access_token`, `id_token` |
| `credential` | provider SDK가 반환한 실제 credential. 원문 저장/로그 금지 |
| `raw_nonce` | Apple nonce 검증용 원문. Apple에서만 사용하고 저장 금지 |
| `provider_client_id` | Apple iOS audience 검증용 client id. Apple에서 iOS bundle id를 보내며 Google/Kakao는 미사용 |

MVP에서 실제로 받을 조합:

| Provider | `credential_type` | `credential` |
| --- | --- | --- |
| Google | `id_token` | Google ID token |
| Apple | `authorization_code` | Apple authorization code |
| Kakao | `access_token` | Kakao access token |

허용하지 않는 조합은 `PROVIDER_CREDENTIAL_INVALID` 또는 별도 validation error로 거부한다. 예를 들어 Google에 `access_token`, Kakao에 `authorization_code`, Apple에 `raw_nonce` 없음은 실패해야 한다.

Google은 MVP 기본 허용 조합에서 `id_token`을 사용한다. Apple은 `authorization_code + raw_nonce`를 보내고, BE가 client secret JWT로 code를 교환하는 방식이다.
Google mobile-app은 `account.authentication.idToken` 값을 보내며 `authorizeServer()`를 호출하지 않는다. 따라서 BE는 Google code credential을 교환하지 않는다.

## Internal Port Shape

`SocialProviderVerifier`는 HTTP DTO에 직접 의존하지 않고 내부 credential 객체 또는 명시적 인자를 받아야 한다.

권장 형태:

```python
OAuthCredentialType = Literal["id_token", "authorization_code", "access_token"]

@dataclass(frozen=True)
class SocialCredential:
    provider: OAuthProvider
    credential_type: OAuthCredentialType
    credential: str
    raw_nonce: str | None = None

@runtime_checkable
class SocialProviderVerifier(Protocol):
    def verify(self, credential: SocialCredential) -> SocialAccount: ...
```

이렇게 하면 `SocialLoginUsecase`가 FastAPI request DTO의 필드명을 직접 알 필요가 없고, provider 검증 adapter만 외부 API 세부사항을 가진다.

## Provider Verification

### Google

입력:

```json
{
  "provider": "google",
  "credential_type": "id_token",
  "credential": "<idToken>",
  "raw_nonce": null
}
```

검증 절차:

1. `credential_type == "id_token"`인지 확인한다.
2. Google public keys/JWKS 또는 검증 라이브러리로 id token signature를 검증한다.
3. `iss`가 Google issuer인지 확인한다.
4. `aud`가 허용된 Google OAuth client id와 일치하는지 확인한다.
5. `exp`가 만료되지 않았는지 확인한다.
6. `sub`가 비어 있지 않은지 확인한다.
7. `SocialAccount(provider="google", oauth_subject=sub, email=..., display_name=...)`을 반환한다.

주의:

- `email`과 `email_verified`는 보조 정보다. 로그인 식별자는 항상 `sub`다.
- id token 원문은 저장하지 않는다.
- id token 검증 실패 시 Greengorae app token을 발급하지 않는다.
- Google code credential, access token 교환, token endpoint 호출은 사용하지 않는다.

필요 설정 후보:

```text
TEMPIO_GOOGLE_OAUTH_CLIENT_ID
```

결정:

- Google은 mobile SDK가 발급한 id token을 백엔드에서 직접 검증한다.
- 별도 backend redirect URI endpoint는 설계하지 않는다.
- 구현 시 허용할 audience/client id를 backend env에 둔다. mobile-app의 Android/iOS/backend Google OAuth client id 중 실제 id token audience로 쓰이는 값을 환경별로 명시한다.
- 따라서 Greengorae BE에는 Google redirect URL endpoint를 만들거나 Google Console에 backend redirect URL을 추가 등록하지 않는다.
- `TEMPIO_GOOGLE_OAUTH_CLIENT_SECRET` 같은 client secret 설정은 두지 않는다.

### Apple

입력:

```json
{
  "provider": "apple",
  "credential_type": "authorization_code",
  "credential": "<appleAuthorizationCode>",
  "raw_nonce": "<rawNonce>",
  "provider_client_id": "<iosBundleId>"
}
```

검증 절차:

1. `credential_type == "authorization_code"`인지 확인한다.
2. `raw_nonce`가 비어 있지 않은지 확인한다.
3. Apple client secret JWT를 생성한다.
4. Apple token endpoint에 authorization code를 교환한다.
5. token endpoint 응답에서 `id_token`을 얻는다.
6. Apple JWKS에서 `kid`에 맞는 public key를 가져온다.
7. id token signature를 검증한다.
8. `iss == "https://appleid.apple.com"`인지 확인한다.
9. `aud`가 Apple client id와 일치하는지 확인한다.
10. `exp`가 만료되지 않았는지 확인한다.
11. `sub`가 비어 있지 않은지 확인한다.
12. id token의 `nonce` claim이 `sha256(raw_nonce)`와 일치하는지 확인한다.
13. `SocialAccount(provider="apple", oauth_subject=sub, email=..., display_name=None)`을 반환한다.

주의:

- Apple은 이름을 최초 승인 시점에만 앱이 받을 수 있으므로 backend verifier에서는 `display_name`을 기대하지 않는다.
- Apple private relay email이 올 수 있고, email이 없을 수도 있다. 계정 병합 기준으로 email을 쓰지 않는다.
- `raw_nonce`, authorization code, Apple refresh token은 DB에 저장하지 않는다.

필요 설정 후보:

```text
TEMPIO_APPLE_CLIENT_ID
TEMPIO_APPLE_TEAM_ID
TEMPIO_APPLE_KEY_ID
TEMPIO_APPLE_PRIVATE_KEY
TEMPIO_APPLE_PRIVATE_KEY_PATH
```

Apple private key가 필요한 이유:

- 현재 mobile-app은 Apple `authorization_code + raw_nonce`를 백엔드에 보내는 방식이다.
- 백엔드가 Apple authorization code를 Apple token endpoint에서 교환하려면 Apple client secret JWT가 필요하다.
- Apple client secret JWT는 Apple Developer에서 발급한 private key로 서명해야 하므로 private key 또는 private key file path가 필요하다.
- 결정: Apple은 `authorization_code + raw_nonce` 방식을 유지하고, BE가 Apple client secret JWT를 만들어 token endpoint에서 code를 교환한다.
- 따라서 BE는 Apple private key 또는 private key file path 설정을 가진다.

범위 결정:

- Apple provider는 iOS only로 지원한다.
- Android active provider는 Google/Kakao만 둔다.
- 별도 웹 프론트엔드 Apple 로그인은 구현하지 않는다.
- Android Apple bridge, provider HTTPS return URL, deep link callback endpoint는 이전 잘못된 scope였고 현재 active requirement가 아니다.

### Kakao

입력:

```json
{
  "provider": "kakao",
  "credential_type": "access_token",
  "credential": "<kakaoAccessToken>",
  "raw_nonce": null
}
```

검증 절차:

1. `credential_type == "access_token"`인지 확인한다.
2. Kakao token info API를 호출해 token이 유효한지 확인한다.
3. token info의 Kakao user id를 얻는다.
4. token info의 `app_id`가 `TEMPIO_KAKAO_APP_ID`와 일치하는지 확인한다.
5. userinfo API를 호출해 같은 user id인지 확인하고 email/display_name 보조 정보를 얻는다.
6. `SocialAccount(provider="kakao", oauth_subject=<kakao_id>, email=..., display_name=...)`을 반환한다.

주의:

- 앱이 보낸 profile/email은 신뢰하지 않는다.
- provider id만 계정 식별자로 사용한다.

필요 설정 후보:

```text
TEMPIO_KAKAO_APP_ID
```

결정:

- Kakao는 client secret 교환 플로우를 만들지 않는다.
- mobile-app이 받은 access token을 BE가 Kakao token info API로 검증한다.
- token info의 `app_id`를 `TEMPIO_KAKAO_APP_ID`와 비교해 다른 Kakao 앱용 token을 거부한다.
- email/display_name은 userinfo API에서 가져오되, 계정 식별자는 항상 Kakao user id다.

## Error Handling

기존 error code를 우선 사용한다.

| 상황 | Error code |
| --- | --- |
| 지원하지 않는 provider | `AUTH_PROVIDER_UNSUPPORTED` |
| provider/credential_type 조합 불일치 | `PROVIDER_CREDENTIAL_INVALID` |
| credential 비어 있음 | `PROVIDER_CREDENTIAL_INVALID` |
| provider credential/code 교환 실패 | `PROVIDER_CREDENTIAL_INVALID` |
| id token signature/issuer/audience/expiry 실패 | `PROVIDER_CREDENTIAL_INVALID` |
| Apple raw nonce 누락/불일치 | `PROVIDER_CREDENTIAL_INVALID` |
| provider 설정 누락 | `AUTH_CONFIG_NOT_READY` |

별도 provider별 세부 error code는 MVP에서는 만들지 않는다. 앱에는 일반 인증 실패 copy를 보여주고, 서버 로그에는 원문 credential 없이 provider와 실패 단계만 남긴다.

로그에 남겨도 되는 예:

```text
provider=google step=id_token_verification result=failed
provider=apple step=nonce_validation result=failed
```

로그에 남기면 안 되는 것:

```text
credential
authorization_code
access_token
id_token
raw_nonce
app access_token
app refresh_token
```

## Settings and Dependencies

### Settings

`app/common/config.py`에 `TEMPIO_` prefix 설정을 추가한다.

현재 구현:

```python
google_oauth_client_id: str = ""

apple_client_id: str = ""
apple_ios_client_id: str = ""
apple_team_id: str = ""
apple_key_id: str = ""
apple_private_key: str = ""
apple_private_key_path: str = ""

kakao_app_id: str = ""
```

`app/common/container.py`에서는 `OAuthSocialProviderVerifier`에 settings 값을 명시적으로 주입한다. adapter와 router가 전역 env를 직접 읽지 않게 한다.

### Dependencies

`httpx`와 `pyjwt[crypto]`는 runtime dependency로 둔다.

JWT/JWKS/ES256 검증 후보:

- `pyjwt[crypto]`
- 또는 `cryptography` + 직접 JWK 처리
- Google 전용 검증에 `google-auth` 사용 가능

선호 초안:

```text
httpx
pyjwt[crypto]
```

이유:

- Google/Apple/Kakao HTTP 호출을 하나의 client로 처리한다.
- Apple client secret JWT 생성과 Apple/Google id token 검증에 ES256/RS256 처리가 필요하다.
- 이미 app token용 `JwtAuthTokenService`는 수동 HS256 구현이므로 provider id token 검증과 분리한다.

## Implementation Steps

### Phase 1. Contract Alignment

수정 파일:

```text
app/core/adapters/inbound/dto/auth_request.py
app/core/ports/social_auth.py
app/core/application/auth/social_login_usecase.py
tests/unit/test_auth_router.py
tests/unit/test_auth_usecases.py
tests/unit/test_auth_ports.py
```

작업:

1. `OAuthCredentialType = Literal["id_token", "authorization_code", "access_token"]` 추가.
2. `SocialLoginRequest`를 `provider`, `credential_type`, `credential`, `raw_nonce`로 변경.
3. `SocialCredential` dataclass 추가.
4. `SocialProviderVerifier.verify(...)`가 `SocialCredential`을 받게 변경.
5. router/usecase tests에서 `provider_token` 기대값 제거.
6. Google/Apple/Kakao credential type 조합 검증 테스트 추가.

완료 기준:

- `provider_token` request는 더 이상 성공 경로 테스트에 남지 않는다.
- mobile-app이 보내는 JSON으로 router/usecase 테스트가 통과한다.

### Phase 2. Verifier Skeleton and Settings

수정 파일:

```text
app/common/config.py
app/common/container.py
app/core/adapters/outbound/oauth_social_provider_verifier.py
tests/unit/test_auth_config.py
tests/unit/test_oauth_social_provider_verifier.py
pyproject.toml
```

작업:

1. provider settings 추가.
2. verifier constructor에 settings 주입.
3. provider별 private method boundary 추가.
4. credential type mismatch, empty credential, raw nonce missing을 외부 API 호출 전에 거부.
5. `httpx`, JWT/JWKS dependency 정리.

완료 기준:

- 설정 누락은 `AUTH_CONFIG_NOT_READY`.
- credential 조합 오류는 `PROVIDER_CREDENTIAL_INVALID`.
- 아직 외부 API mock 전이어도 provider별 method boundary가 테스트된다.

### Phase 3. Google

작업:

1. Google id token 검증 구현.
2. `sub`를 `oauth_subject`로 반환.
3. email/display_name은 있으면 반영하고 없어도 실패하지 않음.

테스트:

- invalid issuer/audience/expiry/sub 거부.
- valid id token이면 `SocialAccount(provider="google", oauth_subject=sub, ...)`.

### Phase 4. Apple

작업:

1. 결정된 `authorization_code + raw_nonce` 방식에 맞춰 Apple client secret JWT 생성과 authorization code token exchange를 구현한다.
2. Apple private key는 BE secret으로 관리한다.
3. Apple JWKS signature 검증.
4. issuer/audience/expiry/sub/nonce 검증.
5. Apple은 iOS only provider로 두며 Android callback bridge를 active scope에 포함하지 않는다.

테스트:

- raw nonce 없음 거부.
- nonce mismatch 거부.
- invalid audience/issuer/expired token 거부.
- valid id token이면 `SocialAccount(provider="apple", oauth_subject=sub, ...)`.

### Phase 5. Kakao

작업:

1. Kakao token info 또는 userinfo API 호출 구현.
2. Kakao user id를 `oauth_subject`로 반환.
3. 필요 시 app id 검증.

테스트:

- invalid token response 거부.
- id 없음 거부.
- valid response면 `SocialAccount(provider="kakao", oauth_subject=id, ...)`.

### Phase 6. End-to-End Smoke

목표:

1. Google id token으로 `/api/v1/auth/social-login` 성공.
2. active membership 없음이면 `join_store_token`만 반환.
3. `POST /api/v1/auth/join-store` 성공 후 app token 발급.
4. 발급된 app access token으로 `GET /api/v1/auth/me` 성공.
5. `POST /api/v1/auth/refresh` 성공.

## Documentation Updates

이번 구현과 함께 갱신해야 하는 문서:

```text
docs/api/mobile-app-api-contract-data-list.md
docs/api/auth-api-task-plan.md
docs/api/backend-api-responsibilities.md
```

필수 수정:

1. `provider_token` request 예시 제거.
2. `credential_type`, `credential`, `raw_nonce` request 예시로 교체.
3. response 예시의 `role`을 `store_role`로 교체.
4. 구 provider-token 계열 포괄 표현을 "provider credential" 또는 provider별 `authorization_code/access_token/id_token`으로 정리.
5. provider credential 원문 로그/저장 금지 규칙 명시.

## 결정 내역과 보류 질문

아래 항목은 구현 중 정리한 결정과 아직 남은 질문이다.

1. **Apple credential strategy**
   - 현재 mobile-app은 `authorization_code + raw_nonce`를 보낸다.
   - 결정: 이 방식을 유지한다.
   - BE는 Apple client secret JWT 생성을 위한 private key 설정을 가진다.

2. **Apple client id**
   - Apple `id_token`의 `aud`는 audience, 즉 "이 token이 어느 앱/client를 대상으로 발급됐는지"를 나타내는 claim이다.
   - BE는 `aud`가 우리 앱의 Apple client id와 맞는지 확인해, 다른 앱용 Apple token/code를 우리 로그인에 쓰지 못하게 막는다.
   - iOS native Apple의 `aud` 검증값은 iOS Bundle ID를 사용한다.
   - 현재 active requirement에서 Android Apple bridge와 Services ID audience 검증은 철회됐다.
   - 현재 mobile-app 기본값 기준 iOS Bundle ID 후보는 `com.greengorae.store`다.
   - 별도 웹 프론트엔드 로그인은 만들지 않는다.

3. **Kakao 검증 endpoint**
   - 결정: Kakao token info API로 access token과 user id를 먼저 검증한다.
   - 결정: token info의 `app_id`가 `TEMPIO_KAKAO_APP_ID`와 일치해야 한다.
   - 결정: userinfo API는 같은 user id인지 재확인하고 email/display_name 보조 정보를 가져오는 데 사용한다.

4. **Provider별 email/name 저장 정책**
   - 여기서 provider는 Google/Apple/Kakao 같은 소셜 로그인 제공자를 뜻한다.
   - 현재 DB는 email unique가 없고 nullable이다.
   - provider가 email/name을 내려주지 않으면 기존 값 유지 또는 기본값 `"사용자"` 사용이 현재 repository 동작이다.
   - provider가 나중에 email/name을 내려주면 기존 null/기본값을 갱신할지 결정해야 한다.

5. **Provider 상세 실패 로그 수준**
   - 결정: provider, 실패 단계, HTTP status 정도만 남긴다.
   - credential 원문은 어떤 경우에도 로그에 남기지 않는다.

결정됨:

- Google은 별도 backend redirect URI endpoint를 만들지 않는다.
- Google Console에 backend redirect URL을 추가 등록하지 않는다.
- Google backend 검증 audience/client id는 mobile-app의 실제 id token audience와 같은 값을 backend env에 둔다.
- Apple provider는 iOS only로 지원한다.
- Android active provider는 Google/Kakao만 둔다.
- 별도 웹 프론트엔드 Apple 로그인은 구현하지 않는다.
- Apple은 `authorization_code + raw_nonce` 방식과 BE client secret JWT 방식을 사용한다.
- Google은 MVP에서 `id_token`을 기본 허용 조합으로 사용한다. Apple은 `authorization_code + raw_nonce`를 유지한다.
- Provider 상세 실패 로그는 원문 secret 없이 provider/단계/status 수준만 남긴다.

보류:

- Provider별 email/name 갱신 정책.

취소된 질문:

- Google redirect URI: id token 직접 검증 방식이므로 별도 backend redirect URI 설계가 필요 없어서 질문에서 제거했다.
- Apple private key 회피를 위한 `id_token + raw_nonce` 대안: 이번에는 사용하지 않는다.
- "Apple Android 자체를 제외할지" 질문: 제외한다. 이전 잘못된 scope/철회된 Android Apple bridge는 현재 active requirement가 아니다.
- "웹 로그인 제품을 만들지" 질문: 만들지 않는다.
- Apple `id_token` 직접 수용 여부: MVP 기본 구현에서는 닫고, Apple private key 회피 대안으로만 남긴다.

## 구현 기록과 결정 로그

작성일: 2026-06-12
브랜치: `feat/be-oauth-social-login`
상태: working tree 반영, commit 없음

### 처리한 것

1. `/api/v1/auth/social-login` request contract를 `provider_token` 중심에서 provider credential 중심으로 바꿨다.
   - 현재 요청 필드는 `provider`, `credential_type`, `credential`, `raw_nonce`, `provider_client_id`다.
   - 이유: Google/Apple/Kakao가 서로 다른 credential 종류를 반환하므로, BE가 provider별 검증 방식을 명시적으로 선택해야 한다.
   - 처리 방식: HTTP DTO는 request shape만 받고, usecase는 이를 `SocialCredential`로 변환해 verifier port에 넘긴다.

2. `SocialProviderVerifier.verify(...)`를 `verify(SocialCredential)` 형태로 바꿨다.
   - 이유: usecase가 Google id token, Apple authorization code, Kakao access token의 세부 검증 규칙을 직접 알면 application 계층이 provider API에 끌려간다.
   - 처리 방식: `SocialCredential` dataclass에 `credential_type`, `raw_nonce`, `provider_client_id`를 넣고, provider adapter가 조합 검증과 외부 검증을 담당한다.

3. Google은 mobile-app이 받은 ID token만 받도록 고정했다.
   - 처리 방식: `credential_type != "id_token"`이면 외부 호출 전에 `PROVIDER_CREDENTIAL_INVALID`로 거부한다.
   - 검증 방식: Google JWKS로 signature를 검증하고, issuer, audience, expiry, `sub`를 확인한다.
   - 이유: mobile-app의 `GoogleSignIn.instance.authenticate()` 결과인 `account.authentication.idToken`을 BE에서 검증하는 흐름이 현재 앱 구조와 맞다.
   - 거부한 방식: Google code credential 교환, Google token endpoint 호출, backend redirect URL, `TEMPIO_GOOGLE_OAUTH_CLIENT_SECRET`.

4. Google mobile SDK 설정은 `serverClientId` 유지, `authorizeServer()` 미사용으로 정리했다.
   - 이유: `serverClientId`는 Android에서 ID token 발급과 BE audience 검증에 필요하다.
   - `authorizeServer()`는 서버용 authorization code를 받는 별도 authorization 흐름이므로 이번 BE 계약과 맞지 않고, 로그인/동의 UI가 추가로 뜰 수 있다.
   - 따라서 mobile은 `serverClientId`를 유지하되 `authorizeServer()`를 호출하지 않고, ID token만 BE로 보낸다.
   - BE의 `TEMPIO_GOOGLE_OAUTH_CLIENT_ID`는 mobile의 effective `GREENGORAE_GOOGLE_SERVER_CLIENT_ID`와 같아야 한다. `serverClientId`가 설정된 상태에서는 Android client id나 iOS client id를 audience로 쓰지 않는다.

5. Apple은 `authorization_code + raw_nonce + provider_client_id` 방식으로 구현했다.
   - 처리 방식: BE가 Apple client secret JWT를 만들고 Apple token endpoint에서 authorization code를 ID token으로 교환한다.
   - 검증 방식: Apple JWKS signature, issuer, audience, expiry, `sub`, `sha256(raw_nonce)`와 nonce claim을 확인한다.
   - 이유: iOS Apple flow에서 Bundle ID audience를 명시적으로 검증해야 하므로 `provider_client_id`가 필요하다.
   - private key 처리: env literal과 file path를 모두 지원한다. local secret은 `.env`와 `.secrets/`처럼 git ignore된 위치에만 둔다.

6. Kakao는 access token 검증으로 구현했다.
   - 처리 방식: Kakao token info API로 token과 user id를 확인하고, `app_id`를 `TEMPIO_KAKAO_APP_ID`와 비교한다.
   - userinfo API는 같은 user id인지 확인하고 email/display_name 보조 정보를 얻는 데 사용한다.
   - 이유: 앱이 보낸 profile/email은 신뢰하지 않고, provider가 확인한 Kakao user id만 계정 식별자로 사용해야 한다.

7. provider credential 원문 저장과 로그 노출을 막았다.
   - 처리 방식: provider credential, authorization code, access token, id token, raw nonce는 DB에 저장하지 않는다.
   - validation error 로그는 field summary만 남기고 raw request input을 남기지 않는다.
   - `AppException`은 4xx면 warning without traceback, 5xx면 error with traceback으로 나눴다.
   - 이유: 로그인 실패나 validation 실패 로그에 credential 원문이 남으면 provider credential이 서버 로그에 유출된다.

8. DB migration은 하지 않았다.
   - 이유: 이번 작업은 provider credential 검증과 기존 session 발급 배관 연결이 목적이고, 새 테이블이나 새 컬럼이 필요하지 않았다.
   - 사용한 저장 모델: 기존 `members.oauth_provider + oauth_subject`, `memberships`, `refresh_tokens`를 그대로 사용한다.
   - 결과: social login 성공 후 active membership이 있으면 access/refresh token을 반환하고, 없으면 `join_store_token`을 반환한다.

### 왜 이 방식인가

- BE가 provider-issued credential을 검증한 뒤에만 Greengorae app token을 발급해야 한다.
- email/name은 provider마다 없거나 바뀔 수 있으므로 계정 식별자로 쓰지 않는다.
- 식별자는 Google/Apple `sub`, Kakao user id처럼 provider가 보증한 subject만 사용한다.
- provider credential/code를 저장하지 않으면 DB 유출 시 외부 provider 권한까지 같이 유출되는 위험을 줄인다.
- Google은 ID token 직접 검증이 mobile native login과 가장 짧게 맞고, 서버용 code flow보다 앱 UX가 단순하다.
- Apple은 authorization code 방식에서 BE client secret이 필요하지만, iOS Apple 지원과 nonce 검증을 한 곳에서 통제할 수 있다.
- Kakao는 token info의 `app_id` 확인으로 다른 Kakao 앱 token 재사용을 막는다.

### 설정 기준

필요한 env:

```text
TEMPIO_GOOGLE_OAUTH_CLIENT_ID
TEMPIO_APPLE_CLIENT_ID
TEMPIO_APPLE_IOS_CLIENT_ID
TEMPIO_APPLE_TEAM_ID
TEMPIO_APPLE_KEY_ID
TEMPIO_APPLE_PRIVATE_KEY
TEMPIO_APPLE_PRIVATE_KEY_PATH
TEMPIO_KAKAO_APP_ID
```

운영 원칙:

- Google client secret은 쓰지 않는다.
- Apple private key는 literal 또는 file path로 읽을 수 있지만, repo에 커밋하지 않는다.
- local key file은 `.secrets/` 같은 git ignore된 위치를 사용한다.
- `TEMPIO_GOOGLE_OAUTH_CLIENT_SECRET`은 현재 코드와 맞지 않으므로 local `.env`와 `compose.yaml`에서 제거했다.

### 검증 기록

실행한 명령:

```bash
PYTHONPATH=. uv run pytest tests/unit/test_oauth_social_provider_verifier.py -q
PYTHONPATH=. uv run pytest tests/unit/test_auth_config.py tests/unit/test_auth_router.py tests/unit/test_auth_usecases.py tests/unit/test_auth_ports.py tests/unit/test_oauth_social_provider_verifier.py -q
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. uv run pytest -p no:cacheprovider -q
git diff --check
rg -n '<google-code-exchange-or-legacy-error-patterns>' app tests docs README.md || true
```

결과:

- OAuth verifier 단위 테스트: 22 passed.
- Auth 관련 단위 테스트: 64 passed.
- 전체 pytest: 284 passed.
- `git diff --check`: 통과.
- 금지 문자열 검색: `app/tests/docs`에는 결과 없음. repo root에 `README.md`가 없어 해당 경로 에러만 출력됨.

주의:

- 위 테스트는 unit/mock 중심이다.
- 실제 Google/Apple/Kakao provider 왕복 테스트는 mobile-app에서 실제 credential을 받아 `/api/v1/auth/social-login`에 넣는 단계가 별도로 필요하다.
- Apple/Kakao negative case는 Google보다 더 보강할 수 있다.

### 병렬 검토 기록

이번 문서 기록 전에 병렬 subagent로 read-only 검토를 돌렸다.

- 구현 검토: DTO, port, usecase, verifier, config가 mobile OAuth contract에 맞는지 확인했다.
- 테스트 검토: provider verifier, router/usecase/config/error handler 테스트 범위와 경고를 확인했다.
- 문서 구조 검토: 새 파일보다 이 OAuth 전용 계획 문서에 결정 로그를 붙이는 방식을 추천했다.
- 모바일 플로우 검토: `serverClientId`와 `authorizeServer()`를 분리해서 판단해야 함을 확인했다.
- 품질 체크리스트 검토: logging, DB migration 없음, env/config, dependency, no-commit 상태를 기록 대상으로 정리했다.

### 남은 일

1. 실제 mobile-app에서 Google/Apple/Kakao credential을 받아 BE `/api/v1/auth/social-login` 왕복 테스트를 수행한다.
2. provider별 email/name 갱신 정책을 결정한다.

## Open Risks

- Apple authorization code 방식은 backend secret 관리에 Apple private key가 추가된다.
- 이전 잘못된 scope/철회된 Android Apple bridge 관련 callback route, Services ID return URL, deep link 설정이 active requirement 문서나 런타임 설정으로 다시 들어오지 않게 해야 한다.
- Provider public key/JWKS 캐싱 정책을 정하지 않으면 매 로그인마다 외부 key fetch가 발생할 수 있다.
- Provider API 장애 시 social-login 전체가 실패한다. fallback으로 app token을 발급하면 안 된다.
- mobile-app과 BE 문서가 현재 일부 불일치하므로 구현과 문서 갱신을 같은 PR/커밋에 묶어야 한다.

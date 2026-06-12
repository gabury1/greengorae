# Social Login Contract Drift RCA

작성일: 2026-06-12

## 결론

이번 Google/Apple 소셜 로그인 401은 mobile-app 요청 JSON 자체가 깨진 문제가 아니다.

- Google 실패의 직접 원인은 **실행 중인 `tempio-server` 컨테이너가 로컬 최신 코드보다 오래된 OAuth verifier 코드로 떠 있는 것**이다.
- Apple 실패의 직접 원인은 **Apple token endpoint가 반환한 `id_token`의 `iat`가 서버 검증 시점보다 약간 미래라서 PyJWT가 `ImmatureSignatureError`로 거부한 것**이다.
- Kakao가 성공하는 이유는 mobile-app과 backend 런타임 모두 `access_token` 계약으로 맞아 있고, Kakao 경로는 JWT `iat` 검증을 하지 않기 때문이다.

`GET /api/v1/mobile/home -> 401 인증 토큰이 필요합니다`는 1차 원인이 아니다. `POST /api/v1/auth/social-login`이 먼저 401로 실패해 앱 access token이 저장되지 않았고, 그 뒤 홈 API가 무토큰으로 호출된 2차 증상이다.

## 사용자가 본 로그

Google:

```text
flutter: [Auth][Google] Starting Google authenticate().
flutter: [Auth][Google] Google authenticate() completed.
flutter: [Auth][Google] Google id token acquired.
flutter: [Auth][Google] Sending Google social-login request (idToken=true).
flutter: [API] POST /api/v1/auth/social-login -> 401
```

Apple:

```text
OAuthSocialProviderVerifier._verify_apple_with_client_id
-> _decode_id_token
-> jwt.exceptions.ImmatureSignatureError: The token is not yet valid (iat)
-> AppException: [401] 소셜 로그인 토큰 검증에 실패했습니다
```

Kakao:

```text
POST /api/v1/auth/social-login -> 200 OK
```

## 현재 의도된 계약

`POST /api/v1/auth/social-login` 요청은 `provider`, `credential_type`, `credential`, optional `raw_nonce`, optional `provider_client_id`를 사용한다.

| Provider | mobile-app이 받는 값 | backend로 보내는 값 | backend 검증 |
| --- | --- | --- | --- |
| Google | Google ID token | `provider=google`, `credential_type=id_token`, `credential=<idToken>` | Google JWKS로 ID token signature/audience/issuer 검증 |
| Apple | iOS authorization code + raw nonce | `provider=apple`, `credential_type=authorization_code`, `credential=<authorizationCode>`, `raw_nonce=<rawNonce>`, `provider_client_id=<iOS bundle id>` | Apple token endpoint 교환 후 Apple JWKS/audience/issuer/nonce 검증 |
| Kakao | access token | `provider=kakao`, `credential_type=access_token`, `credential=<accessToken>` | Kakao token info/userinfo 호출, app id와 user id 검증 |

관련 기준 문서:

- `docs/api/mobile-app-api-contract-data-list.md`
- `docs/api/oauth-implementation-plan.md`
- `../mobile-app/docs/api-contract.md`
- `../mobile-app/docs/social-login-implementation.md`

## Google 원인

### 현상

mobile-app은 Google SDK에서 ID token을 정상 획득하고 `credential_type=id_token`으로 전송한다.

관련 mobile-app 경로:

- `../mobile-app/lib/features/auth/data/google_auth_client.dart`
  - `GoogleSignIn.instance.authenticate()` 호출
  - `account.authentication.idToken`을 backend credential로 사용
- `../mobile-app/lib/features/auth/providers/auth_controller.dart`
  - `socialLoginWithGoogleIdToken(...)`
  - `provider=google`, `credentialType=idToken`
- `../mobile-app/lib/features/auth/models/auth_models.dart`
  - JSON key: `provider`, `credential_type`, `credential`, `raw_nonce`, `provider_client_id`
- `../mobile-app/lib/features/auth/data/auth_repository.dart`
  - `/auth/social-login`으로 POST
- `../mobile-app/lib/core/api/api_client.dart`
  - `/auth/social-login`을 `/api/v1/auth/social-login`으로 확장

### 확정 원인

로컬 backend 파일은 Google `id_token` 방식으로 바뀌어 있지만, 실행 중인 Docker 컨테이너는 아직 Google `authorization_code` 방식만 허용하는 이전 코드로 실행 중이었다.

로컬 최신 코드 기준:

```python
if credential.provider == "google" and credential.credential_type != "id_token":
    raise AppException(AuthErrorCode.PROVIDER_CREDENTIAL_INVALID)
```

실행 중인 컨테이너 코드 기준:

```python
if credential.provider == "google" and credential.credential_type != "authorization_code":
    raise AppException(AuthErrorCode.AUTH_PROVIDER_TOKEN_INVALID)
```

따라서 mobile-app이 보낸 `id_token`은 Google 외부 검증까지 가지 않고 backend shape validation 단계에서 즉시 401이 된다.

### 왜 이런 drift가 생겼는가

`compose.yaml`의 `server` 서비스는 소스 코드를 bind mount하지 않는다. `.secrets`만 `/app/.secrets`로 mount한다.

`Dockerfile`은 빌드 시점에 `COPY . .`로 소스를 이미지에 넣는다. 그래서 로컬 파일을 수정해도 이미 떠 있는 `tempio-server` 컨테이너에는 반영되지 않는다.

즉 OAuth 코드를 바꾼 뒤 다음을 하지 않으면 컨테이너 런타임은 낡은 계약을 계속 사용한다.

```bash
docker compose up -d --build server
```

### Google 수정 전에 확인할 것

1. 컨테이너가 최신 코드로 재빌드됐는지 확인한다.

```bash
docker compose ps
docker exec tempio-server sh -lc 'uv run --no-sync python - <<PY
import inspect
from app.core.adapters.outbound.oauth_social_provider_verifier import OAuthSocialProviderVerifier
print("\\n".join(inspect.getsource(OAuthSocialProviderVerifier).splitlines()[35:75]))
PY'
```

2. Google verifier가 `authorization_code`가 아니라 `id_token`을 허용하는지 확인한다.

3. `.env`/compose 설정에 남은 Google client secret drift가 없는지 확인한다.

최신 Google ID token 직접 검증 방식에서는 Google client secret을 쓰지 않는다. `TEMPIO_GOOGLE_OAUTH_CLIENT_SECRET`은 local `.env`와 `compose.yaml`에서 제거했다.

## Apple 원인

### 현상

Apple은 `social-login` 요청 shape 검증과 Apple token endpoint 교환까지 진행된다. 실패는 token endpoint 이후 받은 Apple `id_token`을 PyJWT로 decode하는 단계에서 난다.

로그 핵심:

```text
jwt.exceptions.ImmatureSignatureError: The token is not yet valid (iat)
```

### 확정 원인

backend `_decode_id_token(...)`은 PyJWT `jwt.decode(...)`에 leeway를 주지 않는다. PyJWT는 기본적으로 `iat`가 현재 시각보다 미래면 `ImmatureSignatureError`를 낸다.

이번 수정에서는 Google/Apple 공통 ID token decode 경로에 60초 bounded leeway를 추가했다. signature, issuer, audience, exp, nonce 검증은 끄지 않는다.

컨테이너/호스트 UTC 시간은 일치했으므로 큰 서버 시간 오류가 아니라, Apple 발급 시각과 서버 검증 시각 사이의 작은 clock skew 또는 발급 직후 검증 타이밍 문제로 보는 것이 맞다.

관련 backend 경로:

- `app/core/adapters/outbound/oauth_social_provider_verifier.py`
  - `_verify_apple_with_client_id(...)`
    - Apple client secret JWT 생성
    - `https://appleid.apple.com/auth/token`에 authorization code 교환
    - 응답의 `id_token` 획득
    - Apple JWKS로 decode
  - `_decode_id_token(...)`
    - `jwt.decode(...)` 호출
    - 60초 leeway 적용
  - nonce 검증
    - `nonce == sha256(raw_nonce)`
  - audience 검증
    - `provider_client_id`로 들어온 iOS bundle id 기준

### Apple 설정 상태

확인 당시 runtime container에는 Apple 설정이 들어와 있었다.

- `apple_ios_client_id`: `com.greengorae.store`
- 당시에는 철회된 Android Apple bridge scope 때문에 Android용 client id도 확인했다. 현재 active requirement가 아니다.
- `apple_team_id`: present
- `apple_key_id`: present
- `apple_private_key_path`: `.secrets/<apple-auth-key>.p8`
- private key file exists

따라서 이번 Apple 401은 설정 누락이 1차 원인이 아니다.

### Apple 수정 방향

수정 시에는 작은 범위의 JWT leeway를 추가하는 쪽이 맞다.

권장 방향:

- Apple/Google ID token decode에 bounded leeway를 둔다. 예: 30-60초.
- signature, issuer, audience, exp, nonce 검증은 끄지 않는다.
- `ImmatureSignatureError`가 leeway 안에서는 통과하고, leeway 밖에서는 실패하는 regression test를 추가한다.

피해야 할 방향:

- `verify_iat=False`로 `iat` 검증 전체를 끄기
- issuer/audience/signature 검증 완화
- nonce 검증 생략

## Kakao가 되는 이유

Kakao는 mobile-app과 backend가 같은 계약을 사용한다.

mobile-app:

- Kakao SDK 로그인
- `OAuthToken.accessToken` 획득
- `provider=kakao`, `credential_type=access_token`

backend:

- `credential_type=access_token`만 허용
- Kakao token info endpoint 호출
- Kakao userinfo endpoint 호출
- `app_id`가 `TEMPIO_KAKAO_APP_ID`와 같은지 확인

Kakao 경로는 JWT `iat` 검증을 하지 않으므로 Apple의 `ImmatureSignatureError`와 무관하다.

## 문서/계약 drift

다음 문서는 최신 계약과 대체로 맞다.

- `docs/api/oauth-implementation-plan.md`
- `docs/api/mobile-app-api-contract-data-list.md`
- `../mobile-app/docs/api-contract.md`

다음 표현은 다음 정리 때 업데이트 후보이다.

- `provider_token` 구계약 표현
- "외부 provider 검증 대기" 표현

현재 backend DTO/runtime은 `kakao`, `google`, `apple`만 받는다. mobile-app도 같은 provider 범위로 맞춘다.

## 수정 체크리스트

다음에 이 버그를 수정할 때는 아래 순서로 확인한다.

1. `.env`, `compose.yaml`, `Settings`의 Google secret drift 정리
   - 최신 결정은 Google ID token 직접 검증이다.
   - `TEMPIO_GOOGLE_OAUTH_CLIENT_SECRET`은 쓰지 않으므로 local `.env`와 `compose.yaml`에서 제거했다.

2. backend verifier runtime 최신화
   - `docker compose up -d --build server`
   - 컨테이너 내부 `OAuthSocialProviderVerifier`가 Google `id_token`을 허용하는지 확인한다.

3. Google 실제 로그인 재검증
   - mobile-app에서 Google 로그인
   - backend 로그에서 `_validate_credential_shape` 실패가 사라졌는지 확인
   - 이후 Google JWKS decode/audience 실패가 나면 `TEMPIO_GOOGLE_OAUTH_CLIENT_ID`가 실제 ID token `aud`와 같은지 확인

4. Apple leeway 구현
   - `_decode_id_token(...)`에 60초 leeway 추가
   - issuer/audience/signature/exp/nonce 검증은 유지
   - Google/Apple decode 호출 인자에 leeway가 전달되는 regression test 추가

5. Apple 실제 로그인 재검증
   - Apple token endpoint가 200인지 확인
   - `ImmatureSignatureError`가 사라졌는지 확인
   - 이후 nonce/audience mismatch가 나면 `raw_nonce`, `provider_client_id`, iOS Bundle ID를 확인

6. docs 정리
   - `provider_token` 구계약 표현 제거
   - backend/mobile-app OpenAPI enum 동기화

## 검증에 사용한 명령

백엔드 전체 테스트:

```bash
PYTHONPATH=. uv run pytest -q
```

결과:

```text
284 passed, 3 warnings
```

모바일 전체 테스트:

```bash
flutter test
```

결과:

```text
141 passed
```

모바일 integration test:

```bash
flutter test integration_test/app_e2e_test.dart
```

결과:

```text
failed before provider auth path:
Expected one widget with text "매장을 연결합니다", found 0
```

이 integration test 실패는 현재 social-login 401 원인과 별개다. 테스트가 provider 인증 경로까지 도달하지 못하고 화면 문구 기대값에서 먼저 실패했다.

## 빠른 판별법

Google 401이 다시 나면 먼저 컨테이너 코드부터 확인한다.

```bash
docker exec tempio-server sh -lc 'uv run --no-sync python - <<PY
import inspect
from app.core.adapters.outbound.oauth_social_provider_verifier import OAuthSocialProviderVerifier
print(inspect.getsource(OAuthSocialProviderVerifier._validate_credential_shape))
PY'
```

출력에 Google `authorization_code`가 보이면 컨테이너가 낡은 것이다. `id_token`이 보이면 다음은 Google ID token `aud`와 `TEMPIO_GOOGLE_OAUTH_CLIENT_ID`를 확인한다.

Apple 401이 다시 나고 로그에 `ImmatureSignatureError`가 보이면 leeway 문제다. `InvalidAudienceError`, `InvalidIssuerError`, nonce mismatch면 다른 원인이다.

## 철회된 Android Apple bridge HTMLResponse RCA

이 section은 이전 잘못된 scope/철회된 Android Apple bridge에 대한 RCA다. 현재 active requirement는 Apple iOS only이며, Android active provider는 Google/Kakao만 둔다.

문제:

- 이전 잘못된 scope에서는 Android Apple Sign In 지원을 위해 `/api/v1/auth/apple/callback` bridge endpoint가 필요하다고 판단했다.
- 그러나 이 endpoint를 `HTMLResponse`로 구현해 meta refresh, script redirect, fallback link가 있는 HTML을 반환한 것은 잘못된 판단이었다.
- backend routing 문서의 "HTML 페이지 라우터는 두지 않는다" 원칙과 충돌했고, `sign_in_with_apple` Android integration 문서의 intent redirect 권장 방식과도 어긋났다.

원인:

- "Android Apple flow에는 HTTPS return URL이 필요하다"는 요구를 "브라우저에 보여줄 중간 HTML 페이지가 필요하다"로 잘못 일반화했다.
- provider callback의 역할과 웹 화면 렌더링의 역할을 분리하지 않았다.
- 로컬 문서의 routing 원칙을 callback 구현 전에 재확인하지 않았다.

현재 정리:

- Android Apple bridge는 철회된 scope다.
- active Auth routing에는 Apple callback endpoint를 두지 않는다.
- Apple은 iOS native flow에서 받은 `authorization_code`, `raw_nonce`, `provider_client_id=<iOS bundle id>`를 `/api/v1/auth/social-login`으로 보내는 방식만 active requirement로 둔다.

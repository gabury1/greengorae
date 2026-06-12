# Social Login Contract Drift Fix Plan

## Goal

BE runtime/config, mobile-app contract, docs, and real provider smoke tests must agree on the social-login contract.

Active providers:

```text
google
apple
kakao
```

The mobile app obtains provider credentials through provider SDKs and sends them to `POST /api/v1/auth/social-login`. The BE verifies provider-issued credentials and issues Greengorae app tokens.

## Current Contract

Request:

```json
{
  "provider": "google",
  "credential_type": "id_token",
  "credential": "provider_credential",
  "raw_nonce": null,
  "provider_client_id": null
}
```

Provider credential strategy:

| Provider | credential_type | credential |
| --- | --- | --- |
| Google | `id_token` | Google ID token from `GoogleSignIn.instance.authenticate()` |
| Apple | `authorization_code` | iOS Apple authorization code with `raw_nonce` and `provider_client_id=<iOS bundle id>` |
| Kakao | `access_token` | Kakao access token |

## Implementation Tasks

1. Keep Google mobile login on `authenticate()` ID token flow. Do not call `authorizeServer()`.
2. Keep Apple iOS on SDK-managed sign-in and send `raw_nonce` plus iOS bundle id `provider_client_id`.
3. Keep Kakao on SDK-managed access token flow.
4. Remove unsupported provider references from mobile-app code, dependencies, native config, OpenAPI, and docs.
5. Remove unsupported provider references from BE active API docs and planning docs.
6. Do not run or author DB migrations without explicit approval.
7. Run targeted BE unit tests and mobile auth tests.
8. Smoke test real provider round trips against local BE:
   - Google credential to `/api/v1/auth/social-login`
   - Apple iOS credential to `/api/v1/auth/social-login`
   - Kakao credential to `/api/v1/auth/social-login`
9. Confirm active membership returns app `access_token` and `refresh_token`; no active membership returns only `join_store_token`.

## Verification

Use grep to ensure active code/config/docs only expose the supported providers:

```bash
rg -n "unsupported provider marker" app tests docs
rg -n "unsupported provider marker" lib test pubspec.yaml pubspec.lock ios android docs README.md
```

Run tests:

```bash
PYTHONPATH=. uv run pytest tests/unit/test_auth_config.py tests/unit/test_auth_router.py tests/unit/test_auth_ports.py tests/unit/test_auth_usecases.py tests/unit/test_oauth_social_provider_verifier.py -q
flutter test test/features/auth/auth_models_test.dart test/features/auth/social_auth_clients_test.dart test/features/auth/auth_controller_test.dart test/features/auth/auth_flow_screen_test.dart test/features/auth/auth_repository_test.dart
```

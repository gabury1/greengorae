from __future__ import annotations

import hashlib
import inspect

import jwt
import pytest

from app.common.config import Settings
from app.common.error import AppException, AuthErrorCode
from app.core.adapters.outbound.auth import oauth_social_provider_verifier
from app.core.adapters.outbound.auth.oauth_social_provider_verifier import OAuthSocialProviderVerifier
from app.core.ports.external.social_auth import SocialCredential


class FakeResponse:
    def __init__(self, payload: dict, *, should_raise: bool = False):
        self.payload = payload
        self.should_raise = should_raise

    def json(self):
        return self.payload

    def raise_for_status(self):
        if self.should_raise:
            raise RuntimeError("provider error")


class FakeHttpClient:
    def __init__(self, *, post_responses=None, get_responses=None):
        self.post_responses = list(post_responses or [])
        self.get_responses = list(get_responses or [])
        self.post_calls = []
        self.get_calls = []
        self.called = False

    def post(self, url, **kwargs):
        self.called = True
        self.post_calls.append((url, kwargs))
        return self.post_responses.pop(0)

    def get(self, url, **kwargs):
        self.called = True
        self.get_calls.append((url, kwargs))
        return self.get_responses.pop(0)


class NoHttpClient:
    def __init__(self):
        self.called = False

    def post(self, url, **kwargs):
        self.called = True
        raise AssertionError("provider HTTP must not be called")

    def get(self, url, **kwargs):
        self.called = True
        raise AssertionError("provider HTTP must not be called")


class FakeSigningKey:
    key = "public-key"


class FakeJwksClient:
    def __init__(self, url):
        self.url = url
        self.tokens = []

    def get_signing_key_from_jwt(self, token):
        self.tokens.append(token)
        return FakeSigningKey()


class FakeJwtDecode:
    def __init__(self, claims):
        self.claims = claims
        self.calls = []

    def __call__(self, token, key, **kwargs):
        self.calls.append((token, key, kwargs))
        return self.claims


class FailingJwtDecode:
    def __init__(self, exc):
        self.exc = exc
        self.calls = []

    def __call__(self, token, key, **kwargs):
        self.calls.append((token, key, kwargs))
        raise self.exc


def valid_settings(**overrides):
    values = {
        "google_oauth_client_id": "google-client-id",
        "apple_client_id": "apple-client-id",
        "apple_ios_client_id": "com.greengorae.store",
        "apple_team_id": "apple-team-id",
        "apple_key_id": "apple-key-id",
        "apple_private_key": "apple-private-key",
        "kakao_app_id": "12345",
        "_env_file": None,
    }
    values.update(overrides)
    return Settings(**values)


def assert_error(exc_info, error_code):
    assert exc_info.value.error_code == error_code


@pytest.mark.parametrize(
    "credential",
    [
        SocialCredential("google", "access_token", "token"),
        SocialCredential("google", "authorization_code", "code"),
        SocialCredential("apple", "access_token", "token", raw_nonce="nonce"),
        SocialCredential("apple", "authorization_code", "code"),
        SocialCredential("kakao", "authorization_code", "code"),
        SocialCredential("kakao", "access_token", ""),
    ],
)
def test_verifier_rejects_invalid_provider_credential_combinations_before_http(credential):
    http_client = FakeHttpClient()
    verifier = OAuthSocialProviderVerifier(settings=valid_settings(), http_client=http_client)

    with pytest.raises(AppException) as exc_info:
        verifier.verify(credential)

    assert_error(exc_info, AuthErrorCode.PROVIDER_CREDENTIAL_INVALID)
    assert http_client.called is False
    assert http_client.post_calls == []
    assert http_client.get_calls == []


@pytest.mark.parametrize(
    "credential",
    [
        SocialCredential("google", "id_token", "google-id-token"),
        SocialCredential(
            "apple",
            "authorization_code",
            "code",
            raw_nonce="nonce",
            provider_client_id="com.greengorae.store",
        ),
        SocialCredential("kakao", "access_token", "token"),
    ],
)
def test_verifier_rejects_missing_provider_settings_before_http(credential):
    http_client = FakeHttpClient()
    verifier = OAuthSocialProviderVerifier(settings=Settings(_env_file=None), http_client=http_client)

    with pytest.raises(AppException) as exc_info:
        verifier.verify(credential)

    assert_error(exc_info, AuthErrorCode.AUTH_CONFIG_NOT_READY)
    assert http_client.post_calls == []
    assert http_client.get_calls == []


def test_google_id_token_claims_become_social_account_without_token_exchange():
    http_client = NoHttpClient()
    jwt_decode = FakeJwtDecode(
        {
            "sub": "google-subject",
            "email": "g@example.com",
            "email_verified": True,
            "name": "Google User",
        }
    )
    jwks_clients = []

    def jwks_factory(url):
        client = FakeJwksClient(url)
        jwks_clients.append(client)
        return client

    verifier = OAuthSocialProviderVerifier(
        settings=valid_settings(),
        http_client=http_client,
        jwt_decode=jwt_decode,
        jwks_client_factory=jwks_factory,
    )

    account = verifier.verify(SocialCredential("google", "id_token", "google-id-token"))

    assert account.provider == "google"
    assert account.oauth_subject == "google-subject"
    assert account.email == "g@example.com"
    assert account.email_verified is True
    assert account.display_name == "Google User"
    assert http_client.called is False
    assert jwks_clients[0].url == "https://www.googleapis.com/oauth2/v3/certs"
    assert jwks_clients[0].tokens == ["google-id-token"]
    assert jwt_decode.calls[0][0] == "google-id-token"
    assert jwt_decode.calls[0][2]["algorithms"] == ["RS256"]
    assert jwt_decode.calls[0][2]["audience"] == "google-client-id"
    assert "https://accounts.google.com" in jwt_decode.calls[0][2]["issuer"]
    assert jwt_decode.calls[0][2]["leeway"] == 60


@pytest.mark.parametrize(
    "decode_error",
    [
        jwt.ExpiredSignatureError("expired"),
        jwt.InvalidSignatureError("bad signature"),
        jwt.InvalidAudienceError("bad audience"),
        jwt.InvalidIssuerError("bad issuer"),
    ],
)
def test_google_id_token_decode_failures_map_to_provider_credential_invalid(decode_error):
    http_client = NoHttpClient()
    jwt_decode = FailingJwtDecode(decode_error)
    verifier = OAuthSocialProviderVerifier(
        settings=valid_settings(),
        http_client=http_client,
        jwt_decode=jwt_decode,
        jwks_client_factory=FakeJwksClient,
    )

    with pytest.raises(AppException) as exc_info:
        verifier.verify(SocialCredential("google", "id_token", "google-id-token"))

    assert_error(exc_info, AuthErrorCode.PROVIDER_CREDENTIAL_INVALID)
    assert http_client.called is False
    assert jwt_decode.calls[0][2]["audience"] == "google-client-id"
    assert "https://accounts.google.com" in jwt_decode.calls[0][2]["issuer"]
    assert jwt_decode.calls[0][2]["leeway"] == 60


def test_google_id_token_missing_sub_maps_to_provider_credential_invalid():
    http_client = NoHttpClient()
    verifier = OAuthSocialProviderVerifier(
        settings=valid_settings(),
        http_client=http_client,
        jwt_decode=FakeJwtDecode({"email": "g@example.com"}),
        jwks_client_factory=FakeJwksClient,
    )

    with pytest.raises(AppException) as exc_info:
        verifier.verify(SocialCredential("google", "id_token", "google-id-token"))

    assert_error(exc_info, AuthErrorCode.PROVIDER_CREDENTIAL_INVALID)
    assert http_client.called is False


def test_whitespace_provider_credential_is_rejected_before_provider_work():
    http_client = NoHttpClient()
    jwks_clients = []

    def jwks_factory(url):
        client = FakeJwksClient(url)
        jwks_clients.append(client)
        return client

    verifier = OAuthSocialProviderVerifier(
        settings=valid_settings(),
        http_client=http_client,
        jwt_decode=FakeJwtDecode({"sub": "google-subject"}),
        jwks_client_factory=jwks_factory,
    )

    with pytest.raises(AppException) as exc_info:
        verifier.verify(SocialCredential("google", "id_token", "   "))

    assert_error(exc_info, AuthErrorCode.PROVIDER_CREDENTIAL_INVALID)
    assert http_client.called is False
    assert jwks_clients == []


def test_google_verification_has_no_token_endpoint_or_client_secret_path():
    source = inspect.getsource(oauth_social_provider_verifier)
    google_source = inspect.getsource(OAuthSocialProviderVerifier._verify_google)

    assert "GOOGLE" + "_TOKEN_URL" not in source
    assert "oauth2.googleapis.com/token" not in source
    assert "www.googleapis.com/oauth2/v4/token" not in source
    assert "accounts.google.com/o/oauth2/token" not in source
    assert "google_oauth_client" + "_secret" not in source
    assert "redirect_uri" not in source
    assert "http_client" not in google_source


def test_apple_authorization_code_uses_client_secret_and_validates_nonce_hash():
    nonce = "raw-nonce"
    nonce_hash = hashlib.sha256(nonce.encode()).hexdigest()
    http_client = FakeHttpClient(post_responses=[FakeResponse({"id_token": "apple-id-token"})])
    jwt_decode = FakeJwtDecode(
        {
            "sub": "apple-subject",
            "email": "a@example.com",
            "email_verified": "true",
            "nonce": nonce_hash,
        }
    )
    jwt_encode_calls = []

    def jwt_encode(payload, key, **kwargs):
        jwt_encode_calls.append((payload, key, kwargs))
        return "apple-client-secret"

    verifier = OAuthSocialProviderVerifier(
        settings=valid_settings(),
        http_client=http_client,
        jwt_decode=jwt_decode,
        jwt_encode=jwt_encode,
        jwks_client_factory=FakeJwksClient,
    )

    account = verifier.verify(
        SocialCredential(
            "apple",
            "authorization_code",
            "apple-code",
            raw_nonce=nonce,
            provider_client_id="com.greengorae.store",
        )
    )

    assert account.provider == "apple"
    assert account.oauth_subject == "apple-subject"
    assert account.email == "a@example.com"
    assert account.email_verified is True
    assert account.display_name is None
    assert http_client.post_calls[0][0] == "https://appleid.apple.com/auth/token"
    assert http_client.post_calls[0][1]["data"]["client_secret"] == "apple-client-secret"
    assert http_client.post_calls[0][1]["data"]["code"] == "apple-code"
    assert jwt_encode_calls[0][0]["iss"] == "apple-team-id"
    assert jwt_encode_calls[0][0]["sub"] == "com.greengorae.store"
    assert jwt_encode_calls[0][2]["algorithm"] == "ES256"
    assert jwt_decode.calls[0][2]["audience"] == "com.greengorae.store"
    assert jwt_decode.calls[0][2]["issuer"] == "https://appleid.apple.com"
    assert jwt_decode.calls[0][2]["algorithms"] == ["RS256"]
    assert jwt_decode.calls[0][2]["leeway"] == 60


def test_apple_rejects_unknown_provider_client_id_before_http():
    http_client = FakeHttpClient()
    verifier = OAuthSocialProviderVerifier(settings=valid_settings(), http_client=http_client)

    with pytest.raises(AppException) as exc_info:
        verifier.verify(
            SocialCredential(
                "apple",
                "authorization_code",
                "apple-code",
                raw_nonce="raw-nonce",
                provider_client_id="com.example.other",
            )
        )

    assert_error(exc_info, AuthErrorCode.PROVIDER_CREDENTIAL_INVALID)
    assert http_client.post_calls == []


def test_apple_requires_provider_client_id_before_http():
    http_client = NoHttpClient()
    verifier = OAuthSocialProviderVerifier(
        settings=valid_settings(),
        http_client=http_client,
        jwt_encode=lambda payload, key, **kwargs: "client-secret",
    )

    with pytest.raises(AppException) as exc_info:
        verifier.verify(
            SocialCredential(
                "apple",
                "authorization_code",
                "apple-code",
                raw_nonce="raw-nonce",
            )
        )

    assert_error(exc_info, AuthErrorCode.PROVIDER_CREDENTIAL_INVALID)


def test_kakao_access_token_uses_provider_id_and_profile_fields():
    http_client = FakeHttpClient(
        get_responses=[
            FakeResponse({"id": 987654321, "app_id": 12345}),
            FakeResponse(
                {
                    "id": 987654321,
                    "kakao_account": {
                        "email": "k@example.com",
                        "is_email_verified": True,
                        "profile": {"nickname": "Kakao User"},
                    },
                }
            ),
        ]
    )
    verifier = OAuthSocialProviderVerifier(settings=valid_settings(), http_client=http_client)

    account = verifier.verify(
        SocialCredential(
            "kakao",
            "access_token",
            "kakao-access-token",
        )
    )

    assert account.provider == "kakao"
    assert account.oauth_subject == "987654321"
    assert account.email == "k@example.com"
    assert account.email_verified is True
    assert account.display_name == "Kakao User"
    assert http_client.get_calls[0][0] == "https://kapi.kakao.com/v1/user/access_token_info"
    assert http_client.get_calls[1][0] == "https://kapi.kakao.com/v2/user/me"
    assert http_client.get_calls[0][1]["headers"] == {"Authorization": "Bearer kakao-access-token"}


def test_provider_http_failure_rejects_login_instead_of_returning_fallback_account():
    http_client = FakeHttpClient(post_responses=[FakeResponse({}, should_raise=True)])
    verifier = OAuthSocialProviderVerifier(settings=valid_settings(), http_client=http_client)

    with pytest.raises(AppException) as exc_info:
        verifier.verify(
            SocialCredential(
                "apple",
                "authorization_code",
                "apple-code",
                raw_nonce="raw-nonce",
                provider_client_id="com.greengorae.store",
            )
        )

    assert_error(exc_info, AuthErrorCode.PROVIDER_CREDENTIAL_INVALID)

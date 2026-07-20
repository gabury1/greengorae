#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Adapters · Outbound(driven)   [폴더: adapters/outbound/auth]
# 왜 이 레이어인가: SocialCredential을 실제 OAuth 제공자(Google/Apple/Kakao)의 HTTP
#   엔드포인트·JWKS·JWT 검증으로 '구현'해 도메인 값객체 SocialAccount로 번역한다.
#   포트(social_auth)가 선언한 신원검증 계약을 httpx·PyJWT라는 구체 인프라로 채우는
#   '안→바깥으로 나가는 문'이라, 조율(application)이나 규칙(domain)이 아닌 driven 어댑터다.
# 의존 규칙: 어댑터는 안쪽(ports·domain)만 향한다. 인프라(httpx/jwt/파일IO)는 이 안에 가두고,
#   바깥에 SocialAccount/SocialCredential(포트 계약 타입)만 노출한다.
# 경계 점검: ✅ import는 ports.social_auth(계약)와 app.common(크로스커팅=config/error)뿐이고,
#   HTTP·JWT·경로 IO를 전부 이 파일 내부에 봉인한다. application/domain/fastapi/sqlalchemy를
#   역참조하지 않으며 다른 어댑터도 끌어오지 않는다 — 의존 화살표가 바깥→안으로만 흐른다.
#═══════════════════════════════════════════════════════
"""소셜 OAuth 신원검증 아웃바운드 어댑터.

목적: ports.social_auth가 요구하는 자격증명 검증 계약을 Google·Apple·Kakao 제공자별
프로토콜로 실제 구현한다.
핵심책임: 제공자 판별 → 자격증명 형태 검증 → (Google) id_token 서명검증,
(Apple) authorization_code 교환 후 id_token+nonce 검증, (Kakao) 액세스토큰으로 앱/유저
정합성 확인 → 성공 시 도메인 값객체 SocialAccount 반환.
주요 협력자: 포트 계약 타입 SocialCredential/SocialAccount(core.ports.social_auth),
설정 Settings·에러 AppException/AuthErrorCode(app.common), 외부 인프라 httpx(제공자 HTTP)와
PyJWT(서명검증·client_secret 서명). httpx/jwt는 테스트 대체가 가능하도록 생성자로 주입한다.
"""
from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

import httpx
import jwt

from app.common.config import Settings
from app.common.error import AppException, AuthErrorCode
from app.core.ports.social_auth import SocialAccount, SocialCredential


GOOGLE_JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
GOOGLE_ISSUERS = ("https://accounts.google.com", "accounts.google.com")
APPLE_TOKEN_URL = "https://appleid.apple.com/auth/token"
APPLE_JWKS_URL = "https://appleid.apple.com/auth/keys"
APPLE_ISSUER = "https://appleid.apple.com"
KAKAO_TOKEN_INFO_URL = "https://kapi.kakao.com/v1/user/access_token_info"
KAKAO_USERINFO_URL = "https://kapi.kakao.com/v2/user/me"
# 제공자와 서버 간 시계 오차 흡수용 허용치(초). id_token exp/iat 검증을 이 여유만큼 느슨하게.
ID_TOKEN_LEEWAY_SECONDS = 60


class OAuthSocialProviderVerifier:
    def __init__(
        self,
        *,
        settings: Settings,
        http_client: Any | None = None,
        # jwt 관련 협력자를 주입 가능하게 둔 이유: 네트워크·서명 없는 단위테스트에서 대체하기 위함.
        jwt_decode: Callable[..., dict[str, Any]] = jwt.decode,
        jwt_encode: Callable[..., str] = jwt.encode,
        jwks_client_factory: Callable[[str], Any] = jwt.PyJWKClient,
    ):
        self.settings = settings
        self.http_client = http_client or httpx.Client(timeout=5.0)
        self.jwt_decode = jwt_decode
        self.jwt_encode = jwt_encode
        self.jwks_client_factory = jwks_client_factory

    def verify(self, credential: SocialCredential) -> SocialAccount:
        # 제공자별로 필요한 설정이 준비됐는지 먼저 게이트한 뒤 해당 검증 경로로 분기.
        self._validate_credential_shape(credential)
        if credential.provider == "google":
            self._require_settings(self.settings.google_oauth_client_id)
            return self._verify_google(credential)
        if credential.provider == "apple":
            apple_client_ids = self._apple_client_ids(credential.provider_client_id)
            self._require_settings(
                self.settings.apple_team_id,
                self.settings.apple_key_id,
                self._apple_private_key(),
                apple_client_ids[0] if apple_client_ids else "",
            )
            return self._verify_apple(credential, apple_client_ids)
        if credential.provider == "kakao":
            self._require_settings(self.settings.kakao_app_id)
            return self._verify_kakao(credential)
        raise AppException(AuthErrorCode.AUTH_PROVIDER_UNSUPPORTED)

    def _validate_credential_shape(self, credential: SocialCredential) -> None:
        # 제공자마다 기대하는 자격증명 종류가 다르다: Google=id_token, Apple=authorization_code(+nonce
        # 필수, 재생공격 방지), Kakao=access_token. 형태 불일치는 검증 시도 전에 조기 차단.
        if not credential.credential.strip():
            raise AppException(AuthErrorCode.PROVIDER_CREDENTIAL_INVALID)
        if credential.provider == "google" and credential.credential_type != "id_token":
            raise AppException(AuthErrorCode.PROVIDER_CREDENTIAL_INVALID)
        if credential.provider == "apple":
            if credential.credential_type != "authorization_code" or not credential.raw_nonce:
                raise AppException(AuthErrorCode.PROVIDER_CREDENTIAL_INVALID)
        if credential.provider == "kakao" and credential.credential_type != "access_token":
            raise AppException(AuthErrorCode.PROVIDER_CREDENTIAL_INVALID)

    def _require_settings(self, *values: str | None) -> None:
        # 필수 설정이 비었으면 '자격증명 오류'가 아니라 '설정 미준비'로 구분해 알린다.
        if any(value is None or not value.strip() for value in values):
            raise AppException(AuthErrorCode.AUTH_CONFIG_NOT_READY)

    def _verify_google(self, credential: SocialCredential) -> SocialAccount:
        try:
            claims = self._decode_id_token(
                credential.credential,
                jwks_url=GOOGLE_JWKS_URL,
                audience=self.settings.google_oauth_client_id,
                issuer=GOOGLE_ISSUERS,
                algorithms=["RS256"],
            )
            subject = claims.get("sub")
            if not subject:
                raise ValueError("missing sub")
            return SocialAccount(
                provider="google",
                oauth_subject=str(subject),
                email=claims.get("email"),
                display_name=claims.get("name"),
                email_verified=self._truthy(claims.get("email_verified")),
            )
        except AppException:
            raise
        # 검증 실패의 구체 원인(서명·만료·키조회 등)을 밖으로 흘리지 않고 단일 자격증명 오류로 수렴.
        except Exception as exc:
            raise AppException(AuthErrorCode.PROVIDER_CREDENTIAL_INVALID) from exc

    def _verify_apple(
        self,
        credential: SocialCredential,
        client_ids: list[str],
    ) -> SocialAccount:
        # Apple은 클라이언트(iOS/웹)마다 aud가 달라 후보 client_id를 순회 시도한다. 단,
        # 요청이 명시적 provider_client_id를 지정했으면 첫 실패에서 멈춰 엉뚱한 aud로 성공하는 걸 막는다.
        last_error: Exception | None = None
        for client_id in client_ids:
            try:
                return self._verify_apple_with_client_id(credential, client_id)
            except AppException as exc:
                last_error = exc
                if credential.provider_client_id:
                    break
            except Exception as exc:
                last_error = exc
                if credential.provider_client_id:
                    break
        raise AppException(AuthErrorCode.PROVIDER_CREDENTIAL_INVALID) from last_error

    def _verify_apple_with_client_id(
        self,
        credential: SocialCredential,
        client_id: str,
    ) -> SocialAccount:
        try:
            # Apple 흐름: 동적 생성한 client_secret으로 authorization_code를 토큰교환 → 받은
            # id_token을 JWKS로 검증. 액세스토큰이 아니라 code라 반드시 교환 단계를 거친다.
            client_secret = self._build_apple_client_secret(client_id)
            response = self.http_client.post(
                APPLE_TOKEN_URL,
                data={
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "code": credential.credential,
                    "grant_type": "authorization_code",
                },
            )
            response.raise_for_status()
            id_token = response.json().get("id_token")
            if not id_token:
                raise ValueError("missing id_token")
            claims = self._decode_id_token(
                id_token,
                jwks_url=APPLE_JWKS_URL,
                audience=client_id,
                issuer=APPLE_ISSUER,
                algorithms=["RS256"],
            )
            subject = claims.get("sub")
            nonce = claims.get("nonce")
            # 클라이언트가 넘긴 raw_nonce를 sha256 해서 토큰의 nonce와 대조 — Apple은 평문이 아닌
            # 해시된 nonce를 심으므로 재생공격 방지를 위해 동일 해시로 비교해야 한다.
            expected_nonce = hashlib.sha256((credential.raw_nonce or "").encode()).hexdigest()
            if not subject or nonce != expected_nonce:
                raise ValueError("invalid apple claims")
            return SocialAccount(
                provider="apple",
                oauth_subject=str(subject),
                email=claims.get("email"),
                display_name=None,
                email_verified=self._truthy(claims.get("email_verified")),
            )
        except AppException:
            raise
        except Exception as exc:
            raise AppException(AuthErrorCode.PROVIDER_CREDENTIAL_INVALID) from exc

    def _verify_kakao(self, credential: SocialCredential) -> SocialAccount:
        try:
            # Kakao는 id_token 서명검증이 아니라 액세스토큰으로 두 엔드포인트를 조회해 정합성을 확인한다.
            headers = {"Authorization": f"Bearer {credential.credential}"}
            token_info_response = self.http_client.get(KAKAO_TOKEN_INFO_URL, headers=headers)
            token_info_response.raise_for_status()
            token_info = token_info_response.json()
            subject = token_info.get("id")
            if subject is None:
                raise ValueError("missing kakao id")
            # 토큰이 '우리 앱'용인지 app_id로 검증 — 타 앱 토큰으로의 신원 위조 차단.
            app_id = token_info.get("app_id")
            if app_id is None or str(app_id) != self.settings.kakao_app_id:
                raise ValueError("kakao app mismatch")

            user_response = self.http_client.get(KAKAO_USERINFO_URL, headers=headers)
            user_response.raise_for_status()
            user = user_response.json()
            # 두 응답의 사용자 id가 어긋나면(토큰 정보 vs 프로필) 신뢰할 수 없으므로 거부.
            user_id = user.get("id")
            if user_id is not None and str(user_id) != str(subject):
                raise ValueError("kakao user mismatch")
            kakao_account = user.get("kakao_account") or {}
            profile = kakao_account.get("profile") or {}
            return SocialAccount(
                provider="kakao",
                oauth_subject=str(subject),
                email=kakao_account.get("email"),
                display_name=profile.get("nickname"),
                email_verified=self._truthy(kakao_account.get("is_email_verified")),
            )
        except AppException:
            raise
        except Exception as exc:
            raise AppException(AuthErrorCode.PROVIDER_CREDENTIAL_INVALID) from exc

    def _decode_id_token(
        self,
        id_token: str,
        *,
        jwks_url: str,
        audience: str,
        issuer: str | tuple[str, ...],
        algorithms: list[str],
    ) -> dict[str, Any]:
        # 제공자 JWKS에서 해당 토큰의 서명키를 조회해 서명·aud·iss·만료(leeway 포함)까지 한 번에 검증.
        signing_key = self.jwks_client_factory(jwks_url).get_signing_key_from_jwt(id_token)
        return self.jwt_decode(
            id_token,
            signing_key.key,
            algorithms=algorithms,
            audience=audience,
            issuer=issuer,
            leeway=ID_TOKEN_LEEWAY_SECONDS,
        )

    @staticmethod
    def _truthy(value: Any) -> bool:
        # 제공자마다 email_verified를 bool 또는 "true" 문자열로 주므로 양쪽을 모두 참으로 수용.
        return value is True or (isinstance(value, str) and value.lower() == "true")

    def _build_apple_client_secret(self, client_id: str) -> str:
        # Apple은 정적 시크릿이 아니라 ES256으로 서명한 단명 JWT를 client_secret으로 요구한다.
        # exp는 Apple 상한인 180일 이내로 잡고, kid 헤더로 어떤 개인키인지 식별시킨다.
        now = datetime.now(UTC)
        payload = {
            "iss": self.settings.apple_team_id,
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(days=180)).timestamp()),
            "aud": APPLE_ISSUER,
            "sub": client_id,
        }
        return self.jwt_encode(
            payload,
            self._apple_private_key(),
            algorithm="ES256",
            headers={"kid": self.settings.apple_key_id},
        )

    def _apple_client_ids(self, requested_client_id: str | None = None) -> list[str]:
        # 요청이 지목한 client_id만 허용하되, 설정에 화이트리스트가 있으면 그 안에 속해야 통과.
        # 화이트리스트 미설정 시엔 요청값을 그대로 신뢰(초기 구성 편의), 단 요청 자체는 반드시 있어야 함.
        configured = self._unique_non_empty(
            [
                self.settings.apple_ios_client_id,
                self.settings.apple_client_id,
            ]
        )
        requested = (requested_client_id or "").strip()
        if not requested:
            raise AppException(AuthErrorCode.PROVIDER_CREDENTIAL_INVALID)
        if not configured:
            return [requested]
        if requested not in configured:
            raise AppException(AuthErrorCode.PROVIDER_CREDENTIAL_INVALID)
        return [requested]

    def _unique_non_empty(self, values: list[str]) -> list[str]:
        result = []
        for value in values:
            trimmed = value.strip()
            if trimmed and trimmed not in result:
                result.append(trimmed)
        return result

    def _apple_private_key(self) -> str:
        # 개인키는 값(env)으로 직접 주입되거나 파일 경로로 주어질 수 있다. 값 우선, 없으면 경로 읽기,
        # 파일 접근 실패 시엔 예외 대신 빈 문자열 → _require_settings 게이트에서 '설정 미준비'로 처리.
        if self.settings.apple_private_key.strip():
            return self.settings.apple_private_key
        if self.settings.apple_private_key_path.strip():
            try:
                return Path(self.settings.apple_private_key_path).read_text()
            except OSError:
                return ""
        return ""

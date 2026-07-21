from __future__ import annotations

"""Supabase Auth(/auth/v1/user)와 JWT 클레임 검증으로 대시보드 access_token을 확인해 DashboardTokenClaims로 번역하는 outbound 어댑터."""

import time
from typing import Any

import httpx
import jwt

from app.common.config import Settings
from app.common.error import AppException, DashboardErrorCode
from app.core.ports.external.dashboard_auth import DashboardTokenClaims, DashboardTokenVerifier


class SupabaseDashboardTokenVerifier(DashboardTokenVerifier):
    def __init__(
        self,
        *,
        settings: Settings,
        http_client: Any | None = None,
        jwt_decode: Any = jwt.decode,
        clock: Any = time.time,
    ):
        # 인프라 협력자(http_client·jwt_decode·clock)를 주입 가능하게 열어둠 = 테스트에서
        # 실제 네트워크/시계 없이 대체하기 위한 이음새. 미주입 시에만 실제 httpx 클라이언트 생성.
        self.settings = settings
        self.http_client = http_client or httpx.Client(timeout=5.0)
        self.jwt_decode = jwt_decode
        self.clock = clock

    def verify(self, access_token: str) -> DashboardTokenClaims:
        project_url = self.settings.supabase_project_url.rstrip("/")
        anon_key = self.settings.supabase_anon_key
        # 설정 미비는 '검증 실패'가 아니라 '구성 안 됨' — 401이 아닌 별도 코드로 구분.
        if not project_url or not anon_key:
            raise AppException(DashboardErrorCode.DASHBOARD_AUTH_NOT_CONFIGURED)

        claims = self._decode_and_validate_claims(access_token, project_url)
        user = self._fetch_user(project_url, anon_key, access_token)
        # 신원은 Supabase가 돌려준 user를 1순위로, JWT 클레임을 폴백으로 삼아 교차 확정.
        subject = str(user.get("id") or claims.get("sub") or "")
        email = str(user.get("email") or claims.get("email") or "").strip().lower()
        # 이메일 인증 여부: user쪽 확인 타임스탬프 또는 클레임 플래그 중 하나라도 참이면 인증됨.
        email_verified = bool(
            user.get("email_confirmed_at") or user.get("confirmed_at") or claims.get("email_verified") is True
        )
        # 신원 3요소가 모두 갖춰져야 통과 — 하나라도 빠지면 인가 거부(403).
        if not subject or not email or not email_verified:
            raise AppException(DashboardErrorCode.DASHBOARD_FORBIDDEN)
        return DashboardTokenClaims(
            oauth_subject=subject,
            email=email,
            email_verified=email_verified,
        )

    def _decode_and_validate_claims(
        self,
        access_token: str,
        project_url: str,
    ) -> dict[str, Any]:
        try:
            # 서명검증은 끄고(verify_signature=False) 클레임만 추출 — 최종 진위는 아래
            # /auth/v1/user 호출(Supabase가 서명·유효성 판정)로 보장하기 때문. exp/aud는 여기서 직접 검사.
            claims = self.jwt_decode(
                access_token,
                options={
                    "verify_signature": False,
                    "verify_aud": False,
                    "verify_exp": False,
                },
            )
        except Exception as exc:
            raise AppException(DashboardErrorCode.DASHBOARD_UNAUTHORIZED) from exc

        issuer = str(claims.get("iss") or "")
        # 발급자 기대값: 명시 설정이 있으면 그걸, 없으면 project_url에서 규약대로 유도.
        expected_issuer = self.settings.supabase_jwt_issuer.strip() or f"{project_url}/auth/v1"
        if issuer != expected_issuer:
            raise AppException(DashboardErrorCode.DASHBOARD_UNAUTHORIZED)

        audience = claims.get("aud")
        expected_audience = self.settings.supabase_jwt_audience
        # aud는 문자열일 수도 리스트일 수도 있어(Supabase/JWT 스펙) 양쪽 형태 모두 수용.
        if isinstance(audience, list):
            audience_ok = expected_audience in audience
        else:
            audience_ok = audience == expected_audience
        if not audience_ok:
            raise AppException(DashboardErrorCode.DASHBOARD_UNAUTHORIZED)

        expires_at = claims.get("exp")
        # exp가 수치가 아니거나 이미 지났으면 만료 — 시계(clock)는 주입값이라 테스트로 고정 가능.
        if not isinstance(expires_at, int | float) or expires_at <= self.clock():
            raise AppException(DashboardErrorCode.DASHBOARD_UNAUTHORIZED)
        return claims

    def _fetch_user(
        self,
        project_url: str,
        anon_key: str,
        access_token: str,
    ) -> dict[str, Any]:
        try:
            response = self.http_client.get(
                f"{project_url}/auth/v1/user",
                headers={
                    "apikey": anon_key,
                    "Authorization": f"Bearer {access_token}",
                },
            )
            response.raise_for_status()
            user = response.json()
        # HTTP 4xx/5xx는 토큰 자체가 거부된 것 → 인증 실패(401)로 매핑.
        except httpx.HTTPStatusError as exc:
            raise AppException(DashboardErrorCode.DASHBOARD_UNAUTHORIZED) from exc
        # 그 외(연결 불가·JSON 파싱 실패 등)는 사용자 잘못이 아닌 구성/인프라 문제로 구분.
        except Exception as exc:
            raise AppException(DashboardErrorCode.DASHBOARD_AUTH_NOT_CONFIGURED) from exc
        if not isinstance(user, dict):
            raise AppException(DashboardErrorCode.DASHBOARD_UNAUTHORIZED)
        return user

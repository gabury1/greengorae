"""NotConfiguredDashboardTokenVerifier 유닛 테스트.

정식 OAuth 검증기가 오기 전까지의 자리표시 어댑터가
DASHBOARD_AUTH_NOT_CONFIGURED를 올바르게 던지는지 확인한다.
"""

import pytest

from app.common.error import AppException, DashboardErrorCode
from app.core.adapters.outbound.auth.not_configured_dashboard_token_verifier import (
    NotConfiguredDashboardTokenVerifier,
)


def test_not_configured_verifier_raises_not_configured():
    verifier = NotConfiguredDashboardTokenVerifier()
    with pytest.raises(AppException) as exc_info:
        verifier.verify("any-token")
    assert exc_info.value.error_code == DashboardErrorCode.DASHBOARD_AUTH_NOT_CONFIGURED


def test_not_configured_verifier_raises_regardless_of_token_value():
    verifier = NotConfiguredDashboardTokenVerifier()
    for token in ["", "Bearer abc.def.ghi", "some-random-token"]:
        with pytest.raises(AppException) as exc_info:
            verifier.verify(token)
        assert exc_info.value.error_code == DashboardErrorCode.DASHBOARD_AUTH_NOT_CONFIGURED

"""error 패키지 공개 API 취합 지점."""

# NOTE: 서브모듈 파일명이 error_code(BaseErrorCode 정의)와 errorcode(영역별 코드)로 갈려 있는데,
#       facade가 둘을 하나의 네임스페이스로 흡수해 이 명명 분기를 소비자에게 감춘다.
from app.common.error.error_code import BaseErrorCode
from app.common.error.app_exception import AppException
from app.common.error.errorcode import (
    AuthErrorCode,
    DashboardErrorCode,
    DeviceErrorCode,
    InfraErrorCode,
    MemberErrorCode,
    MembershipErrorCode,
    MobileErrorCode,
    OpsErrorCode,
    StoreErrorCode,
    TelemetryErrorCode,
    ZoneErrorCode,
)

# __all__: `from app.common.error import *` 시 노출 표면을 명시적으로 고정 —
#          facade가 보증하는 공개 계약의 경계다.
__all__ = [
    "BaseErrorCode",
    "AppException",
    "AuthErrorCode",
    "DashboardErrorCode",
    "DeviceErrorCode",
    "InfraErrorCode",
    "MemberErrorCode",
    "MembershipErrorCode",
    "MobileErrorCode",
    "OpsErrorCode",
    "StoreErrorCode",
    "TelemetryErrorCode",
    "ZoneErrorCode",
]

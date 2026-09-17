"""error 패키지 공개 API 취합 지점.

목적: 에러코드와 예외를 흩어진 서브모듈에서 끌어와 `app.common.error` 한 경로로 노출,
      호출측이 내부 파일 구조(error_code vs errorcode)를 몰라도 되게 한다.
핵심 책임: 재-export만 수행 — 로직·상태·부작용 없음.
주요 협력자:
  - error_code.BaseErrorCode: 모든 에러코드의 기반 계약.
  - app_exception.AppException: 도메인/애플리케이션이 던지는 공용 예외.
  - errorcode.*: 인증·대시보드·디바이스·인프라·회원·멤버십·모바일 등 영역별 에러코드 집합.
"""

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
